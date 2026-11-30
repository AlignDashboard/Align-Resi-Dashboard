"""
fetch_drive.py
--------------
Authenticates to Google Drive with a service account and downloads report
files from the configured subfolders into ./_downloads/<report_type>/.

Env vars (set as GitHub secrets):
  GDRIVE_SA_KEY      -- the full service-account JSON (as a string)
  GDRIVE_FOLDER_ID   -- the ID of the PARENT folder that holds the subfolders
                        ("Report Lander" -- where the Gmail filer drops reports)
  GDRIVE_REFERENCE_FOLDER_ID
                     -- optional. The ID of the LIBRARY folder ("Resi Dashboard")
                        holding hand-curated, long-lived material rather than
                        periodic report drops: keys, reference docs, the unit
                        directory. An entry in report_map.json with
                        "tree": "reference" is looked up here instead of under
                        GDRIVE_FOLDER_ID. Unset means those entries are skipped,
                        with a line in the log saying so.

Reads config/report_map.json to know which subfolders to pull and what
report_type to tag them with. Subfolders with status != "active" are skipped
(they have no parser yet) but logged so you can see what's waiting.

Two passes, in this order:

  1. THE FOLDER PASS. Every active entry's own folder, exactly as before. This
     is what the Gmail filer's organisation is for, and it is unchanged.

  2. THE RESCUE SWEEP. Then every other folder in the drop tree, including
     _Unsorted, looking for files nobody claimed that match an entry's
     name_patterns. A report that was filed into the wrong folder still reaches
     its parser, and the log says where it was found.

The point of the second pass is that folder organisation stops being the only
thing standing between a report and the pipeline. Before it existed, four weeks
of reports sat in _Unsorted because no routing rule matched their names, and
nothing downstream could tell. Organisation is still maintained -- it is just no
longer load-bearing.

A file whose parse an earlier run kept is not downloaded at all, with
--skip-parsed (update.yml passes it; nothing else does). Drive reports each
file's md5 in the listing, and parse_cache keys a file on exactly that, so the
fetch can ask the cache whether it already holds this file's parse before
fetching a byte. The manifest still lists the file -- with its Drive id and
md5, and "downloaded": false -- so the build sees the same set of files either
way, and if it needs the bytes after all it downloads them then (fetch_one).

The sweep is deliberately scoped and will not touch:
  - the reference tree, which is the owner's curated library. Archived copies of
    superseded reports live there; sweeping it would feed a seven-week-old rent
    roll back into today's numbers.
  - any folder named in NEVER_SWEEP, wherever it appears.
  - a file already claimed by the folder pass.
  - a file matching two entries with different report_types -- that is reported,
    not guessed at.
"""

import fnmatch
import os
import io
import json
import pathlib
import sys

import parse_cache

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
DL_ROOT = pathlib.Path("_downloads")

# Drive answers the odd request with a 500 ("Unknown Error") or a 429, and one
# of those used to end the run: #111 (2026-10-05) died five minutes into the
# fetch on a single download and published nothing. The client library retries
# exactly those, with exponential backoff, when it is told how many times --
# the default is never. Five is about a minute of backoff at worst.
API_RETRIES = 5

# Folders the rescue sweep never reads, wherever they appear. An archive holds
# superseded copies of live reports on purpose: "2026-07-14 RentRoll…" next to
# four other July exports is a decision, not a misfile, and pulling it back in
# would publish stale figures as current.
NEVER_SWEEP = {"Archive Reports", "Archive"}

# How far below a registered folder the folder pass walks. See contents().
MAX_SUBFOLDER_DEPTH = 2

# Report types --skip-parsed always downloads, because something other than
# the parser reads the file from _downloads/. A file left in Drive is only
# safe when the parse is the one thing that would have read it.
READ_FROM_DISK = {
    "bldg_metrics_csv": "build_pipeline.sh fills the scorecard from the newest "
                        "CSV in _downloads/bldg_metrics_csv/",
}

# A file whose Drive name has lost its extension. Drive keeps the file's type
# in mimeType whatever the name says, but every entry's file_glob is matched
# against the name, and openpyxl refuses a path that does not end in an Excel
# extension before it reads a byte. The Landing's rent roll of 2026-11-30
# arrived as "2026-11-30 RentRoll11_30_2026 - Landing": the folder pass left it
# out on the glob, the rescue sweep took it on its name, and the parser would
# have refused it. So a name with no extension the pipeline knows gets the one
# its Drive type implies, and the log says it did. A name that already carries
# one is never touched, right or wrong: the lease tradeout report is an .xlsx
# named .XLS, and its parser deals with that from the bytes.
MIME_EXT = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "application/vnd.ms-excel.sheet.macroEnabled.12": ".xlsm",
    "application/vnd.ms-excel": ".xls",
    "text/csv": ".csv",
    "application/pdf": ".pdf",
}
KNOWN_EXT = set(MIME_EXT.values()) | {".xltx", ".xltm", ".txt", ".json",
                                      ".docx", ".doc", ".zip"}


def with_extension(f):
    """f, or a copy named with the extension its Drive type implies."""
    ext = MIME_EXT.get(f.get("mimeType"))
    name = f.get("name", "")
    if not ext or os.path.splitext(name)[1].lower() in KNOWN_EXT:
        return f
    return dict(f, name=name + ext, drive_name=name)


def _service():
    key = json.loads(os.environ["GDRIVE_SA_KEY"])
    creds = service_account.Credentials.from_service_account_info(key, scopes=SCOPES)
    return build("drive", "v3", credentials=creds)


def _list_children(svc, parent_id, mime=None):
    q = f"'{parent_id}' in parents and trashed=false"
    if mime:
        q += f" and mimeType='{mime}'"
    out, token = [], None
    while True:
        resp = svc.files().list(
            q=q, spaces="drive",
            # createdTime/modifiedTime are what the dashboard reports as "data
            # last updated" for a Drive-fed report — when the file landed in the
            # folder, as distinct from the period the report covers.
            # md5Checksum keys the parse cache, so --skip-parsed can tell a
            # file it already holds the parse of without downloading it.
            fields=("nextPageToken, files(id, name, mimeType, "
                    "createdTime, modifiedTime, md5Checksum, size)"),
            pageToken=token,
            includeItemsFromAllDrives=True, supportsAllDrives=True,
        ).execute(num_retries=API_RETRIES)
        out.extend(resp.get("files", []))
        token = resp.get("nextPageToken")
        if not token:
            break
    return out


def _download(svc, file_id, dest):
    req = svc.files().get_media(fileId=file_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with io.FileIO(dest, "wb") as fh:
        dl = MediaIoBaseDownload(fh, req)
        done = False
        while not done:
            _, done = dl.next_chunk(num_retries=API_RETRIES)


_build_svc = None


def fetch_one(item):
    """Download one file a --skip-parsed fetch left in Drive, for a build that
    needs its bytes after all: main moved and a parser changed, the cache's
    self-check picked this file, or the kept parse would not read.

    Every way this can fail ends the run, loudly. The alternative is a build
    that goes on without the file, which publishes as though the report had
    never arrived -- the failure this pipeline is most careful about."""
    global _build_svc
    name = item.get("name")
    where = f"{item.get('found_in')}/{name}"
    if not item.get("drive_id"):
        raise SystemExit(f"::error::{where} is not on disk and the manifest has "
                         f"no Drive id to download it by")
    if not os.environ.get("GDRIVE_SA_KEY"):
        raise SystemExit(f"::error::the build needs {where}, which the fetch "
                         f"left in Drive because its parse was kept, and "
                         f"GDRIVE_SA_KEY is not set in this step to download it")
    dest = pathlib.Path(item["path"])
    try:
        if _build_svc is None:
            _build_svc = _service()
        _download(_build_svc, item["drive_id"], dest)
    except Exception as e:                            # noqa: BLE001
        dest.unlink(missing_ok=True)
        raise SystemExit(f"::error::the build needs {where} and it could not be "
                         f"downloaded: {e}")
    got = parse_cache.md5_file(dest)
    if item.get("md5") and got != item["md5"]:
        # Its arrival time and checksum in the manifest describe the copy the
        # fetch listed, not this one. The next run lists the new copy.
        dest.unlink()
        raise SystemExit(f"::error::{where} changed in Drive after the fetch "
                         f"listed it (md5 {item['md5']} then, {got} now); the "
                         f"next run reads the new copy")
    print(f"[fetched] {where} -- downloaded for the build, which needed its "
          f"bytes after all")


def main():
    # --all also downloads folders that have no parser yet, into
    # _downloads/_pending/<folder>/. For inspecting a new report format; the
    # daily pipeline never passes it, so nothing unparsed reaches the build.
    fetch_pending = "--all" in sys.argv
    cfg = json.load(open("config/report_map.json"))

    # --skip-parsed leaves a file in Drive when the parse cache already holds
    # its parse. Only update.yml passes it: refresh_comps.yml reads its files
    # straight from _downloads/, and so would anything else that is not the
    # build. The cache is the build's own (PARSE_CACHE, _cache/parse), so the
    # two cannot be looking in different places.
    cache = None
    if "--skip-parsed" in sys.argv:
        cache = parse_cache.from_env()
        if not isinstance(cache, parse_cache.ParseCache):
            print("[info] --skip-parsed: PARSE_CACHE is off, so every file is "
                  "downloaded")
            cache = None

    # --only <report_type> (repeatable) narrows the run to one feed. The daily
    # pipeline never passes it and is unchanged; it exists because the whole
    # fetch has taken four and a half hours (open item A15) and one feed can
    # arrive several times a day. A scoped run also skips the unmapped-folder
    # report below: that walks every folder in the drop tree, which is most of
    # what the scan costs, and a run that was told which feed it wants is not
    # the run that should be announcing new report types.
    only = {sys.argv[i + 1] for i, a in enumerate(sys.argv)
            if a == "--only" and i + 1 < len(sys.argv)}
    if only:
        known = {e.get("report_type") for e in cfg["subfolders"]}
        unknown = only - known
        if unknown:
            sys.exit(f"--only: no report_map.json entry has report_type "
                     f"{sorted(unknown)} -- known types are {sorted(k for k in known if k)}")
        cfg["subfolders"] = [e for e in cfg["subfolders"]
                             if e.get("report_type") in only]
        print(f"[info] --only {sorted(only)}: {len(cfg['subfolders'])} entr(ies) "
              f"of the report map, and no scan for unmapped folders")
    svc = _service()
    parent = os.environ["GDRIVE_FOLDER_ID"]
    reference_parent = os.environ.get("GDRIVE_REFERENCE_FOLDER_ID") or None

    DL_ROOT.mkdir(parents=True, exist_ok=True)

    FOLDER_MIME = "application/vnd.google-apps.folder"

    # Two trees, because two kinds of thing live in Drive and they are not
    # organised alike. "reports" is the Gmail filer's drop folder, one subfolder
    # per report type, churning daily. "reference" is the library the owner
    # curates by hand -- keys, long-lived documents, the unit directory -- which
    # sits outside the drop tree on purpose, so automation does not churn it.
    # An entry names its tree; the default is reports.
    def subfolders_of(parent_id):
        return {f["name"]: f["id"] for f in _list_children(svc, parent_id)
                if f["mimeType"] == FOLDER_MIME}

    trees = {"reports": subfolders_of(parent), "reference": {}}
    print(f"[info] parent folder contains {len(trees['reports'])} subfolder(s): "
          f"{sorted(trees['reports'])}")
    if reference_parent:
        trees["reference"] = subfolders_of(reference_parent)
        print(f"[info] reference folder contains {len(trees['reference'])} "
              f"subfolder(s): {sorted(trees['reference'])}")
    else:
        print('[info] GDRIVE_REFERENCE_FOLDER_ID is not set -- entries marked '
              '"tree": "reference" are skipped this run')

    def folders_for(entry):
        return trees.get(entry.get("tree", "reports"), {})

    def contents(entry):
        """Every file in an entry's folder, including two levels of subfolders.

        The owner groups a feed's files once there is more than one building's
        or one market's worth, and a folder pass that read only direct children
        would report the folder as empty while the files sat below it. The
        rescue sweep is no backstop for that: it walks the drop tree's top level
        too. So a registered folder's own subfolders are read as part of it,
        which is what "drop it in Drive and the pipeline picks it up" has to
        mean.

        Two levels because that is what the groupings actually are. Budgets is
        grouped one deep, by property (Budgets/Landing/). The comp exports are
        grouped twice -- by market and then by which of the paired exports it is
        (Comps/Oakland/Simple/) -- because the market is the thing a reader
        picks first and the Simple/Full split is a property of every market.

        A fixed depth, not a recursion, and never through NEVER_SWEEP. Both
        guards are here for one reason: walk far enough and you eventually find
        an archive, and republishing a superseded report as current is the
        failure this whole file is careful about. A folder deeper than the walk
        gets a line rather than silence -- an unread folder that says nothing is
        exactly how Budgets/Landing/ stranded two budgets.

        An entry can also name subfolders of its own that no parser reads, in
        `skip_subfolders`. That is not an archive: Comps/<market>/Full holds the
        newest formatted twin of every comp export, filed there on purpose for
        anyone who wants to open one, and at 2-4 MB apiece fetching them daily
        buys a log line saying the parser skipped them. Matched by folder name
        at any depth, like NEVER_SWEEP, and logged for the same reason.
        """
        root = folders_for(entry)[entry["drive_folder"]]
        skip = set(entry.get("skip_subfolders") or ())
        out = []

        def walk(folder_id, rel, depth):
            for f in _list_children(svc, folder_id):
                if f["mimeType"] != FOLDER_MIME:
                    out.append(dict(with_extension(f), _sub=rel or None))
                    continue
                here = f"{rel}/{f['name']}" if rel else f["name"]
                where = f"{entry['drive_folder']}/{here}"
                if f["name"] in NEVER_SWEEP:
                    print(f"[info] '{where}' not read "
                          f"(NEVER_SWEEP: an archive of superseded reports)")
                    continue
                if f["name"] in skip:
                    # Not an archive and not a mistake: a folder this feed files
                    # on purpose and no parser reads. Saying so every run is the
                    # point -- an unread folder that says nothing is how
                    # Budgets/Landing/ stranded two budgets.
                    print(f"[info] '{where}' not read (skip_subfolders on the "
                          f"'{entry['drive_folder']}' entry: filed for people, "
                          f"not for a parser)")
                    continue
                if depth + 1 > MAX_SUBFOLDER_DEPTH:
                    print(f"[warn] '{where}' is deeper than the folder pass "
                          f"walks ({MAX_SUBFOLDER_DEPTH} level(s)) — its files "
                          f"are not read")
                    continue
                walk(f["id"], here, depth + 1)

        walk(root, "", 0)
        return out

    manifest = []
    # Folders the config does not mention at all — a report dropped in one of
    # these is invisible to the pipeline, so say so rather than ignore it.
    # Only the reports tree is checked for strays: the library is the owner's to
    # arrange, and warning about every folder in it would be noise, not a finding.
    folders = trees["reports"]
    unmapped = [] if only else sorted(
        set(folders) - {e["drive_folder"] for e in cfg["subfolders"]
                        if e.get("tree", "reports") == "reports"})
    for name in unmapped:
        files = contents({"drive_folder": name})
        # The Gmail filer names a folder after the report type when nothing
        # matches a rule, so a folder appearing here is usually a NEW REPORT
        # TYPE arriving rather than a mistake. Say that plainly -- this line is
        # the daily prompt to add a parser.
        label = ("NEW REPORT TYPE" if name != "_Unsorted"
                 else "unnamed files")
        print(f"[warn] {label}: '{name}' is not in report_map.json — {len(files)} "
              f"file(s) not read by the pipeline (the name sweep below may still "
              f"rescue some): {[f['name'] for f in files]}")
        # --all (the inspect workflow) downloads even these, into _pending/, so
        # a file mis-filed into _Unsorted can have its structure read from the
        # inspect log. The daily pipeline still ignores unmapped folders.
        if fetch_pending:
            for f in files:
                dest = DL_ROOT / "_pending" / name / f["name"]
                _download(svc, f["id"], dest)
                print(f"[ok] downloaded (unmapped) {name}/{f['name']}")

    claimed = set()   # Drive file ids the folder pass took, so the sweep cannot double-count
    taken = set()     # paths this run has given a file, downloaded or left in Drive
    tally = {"downloaded": [0, 0], "left": [0, 0]}    # files, bytes

    def take(entry, f, found_in, rescued=False):
        dest = DL_ROOT / entry["report_type"] / f["name"]
        if dest in taken:
            # Two folders holding the same filename would otherwise silently
            # overwrite each other on disk and the second parse would win.
            # Counted by path rather than by what is on disk, because a file
            # left in Drive is on no disk.
            print(f"[note] {found_in}/{f['name']} skipped — a file of that name "
                  f"was already taken for {entry['report_type']}")
            return
        taken.add(dest)
        claimed.add(f["id"])
        # landed_at: when this report showed up in Drive. createdTime is the
        # arrival; modifiedTime is later only if someone edited it in place,
        # and an edited report is newer data, so take the later of the two.
        landed_at = max(x for x in (f.get("createdTime"), f.get("modifiedTime")) if x) \
            if (f.get("createdTime") or f.get("modifiedTime")) else None
        item = {"report_type": entry["report_type"],
                "parser": entry["parser"],
                "path": str(dest), "name": f["name"],
                "landed_at": landed_at,
                "found_in": found_in,
                "rescued_by_name": rescued,
                "drive_created_time": f.get("createdTime"),
                "drive_modified_time": f.get("modifiedTime"),
                "drive_id": f["id"],
                "md5": f.get("md5Checksum")}
        if f.get("drive_name"):
            item["drive_name"] = f["drive_name"]
            print(f"[note] {found_in}/{f['drive_name']!r} has no extension in "
                  f"Drive; read as {f['name']!r}, the type Drive records for it")
        size = int(f.get("size") or 0)
        left = (cache is not None and item["md5"]
                and entry["report_type"] not in READ_FROM_DISK
                and cache.has(item, entry["parser"]))
        if left:
            # A copy from an earlier local run would be read in place of the
            # file the manifest describes, so it goes unless it is that file.
            if dest.exists() and parse_cache.md5_file(dest) != item["md5"]:
                dest.unlink()
        else:
            _download(svc, f["id"], dest)
            # The key is the bytes the parser reads. Drive's checksum should be
            # theirs; if the file changed between the listing and the download,
            # the download is what gets parsed, so it is what gets keyed.
            item["md5"] = parse_cache.md5_file(dest)
        item["downloaded"] = not left
        tally["left" if left else "downloaded"][0] += 1
        tally["left" if left else "downloaded"][1] += size
        manifest.append(item)
        print(f"[{'rescued' if rescued else 'ok'}] "
              f"{'kept, not downloaded:' if left else 'downloaded'} {found_in}/{f['name']}"
              + (f" (landed in Drive {landed_at})" if landed_at else "")
              + (f" — filed outside its own folder, matched on name as "
                 f"{entry['report_type']}" if rescued else ""))

    def matches(filename, entry):
        low = filename.lower()
        return any(fnmatch.fnmatch(low, pat.lower())
                   for pat in entry.get("name_patterns") or ())

    # Folders more than one active entry reads. Daily Leasing Reports is four
    # report families in one folder (A11), and "the pipeline picks a parser by
    # name_patterns, never by folder" has to be true of the folder pass as well
    # as the sweep: glob alone handed every file to every entry, so each 5-6 MB
    # Madelon daily report was loaded in full by the renewal-tracker parser just
    # to be rejected -- 29 of them, every run, a large part of what took the
    # daily build past GitHub's six-hour limit.
    def sharing(entry):
        key = (entry.get("tree", "reports"), entry["drive_folder"])
        return [e for e in cfg["subfolders"]
                if e is not entry and e.get("status") == "active"
                and e.get("name_patterns")
                and (e.get("tree", "reports"), e["drive_folder"]) == key]

    for entry in cfg["subfolders"]:
        name = entry["drive_folder"]
        folders = folders_for(entry)
        where = "" if entry.get("tree", "reports") == "reports" else " [reference]"
        if entry.get("status") != "active":
            # List it anyway. Skipping silently means a report can sit in a
            # pending folder for weeks with nothing in the log to show it, and
            # the filename usually carries the property code.
            if name in folders:
                files = contents(entry)
                print(f"[skip] '{name}'{where} (no parser yet) — {len(files)} "
                      f"file(s) waiting: {[f['name'] for f in files]}")
                if fetch_pending:
                    for f in files:
                        dest = DL_ROOT / "_pending" / name / f["name"]
                        _download(svc, f["id"], dest)
                        print(f"[ok] downloaded (unparsed) {name}/{f['name']}")
            else:
                print(f"[skip] '{name}' (no parser yet, folder absent)")
            continue
        if name not in folders:
            if entry.get("tree") == "reference" and not reference_parent:
                print(f"[skip] '{name}' [reference] — GDRIVE_REFERENCE_FOLDER_ID "
                      f"is not set, so the library was not scanned")
            else:
                print(f"[warn] subfolder '{name}'{where} not found in Drive parent")
            continue
        files = contents(entry)
        # file_glob splits a folder that holds more than one kind of file:
        # EliseAI Reports carries both the weekly funnel .xlsx and the
        # building-metrics .csv, each with its own report_type entry.
        glob = entry.get("file_glob") or "*"
        skipped = [f["name"] for f in files if not fnmatch.fnmatch(f["name"], glob)]
        files = [f for f in files if fnmatch.fnmatch(f["name"], glob)]
        print(f"[info] '{name}'{where} ({glob}) contains {len(files)} file(s): "
              f"{[f['name'] for f in files]}")
        if skipped:
            # a file that matches no entry's glob must stay visible in the log,
            # or it can sit in the folder for weeks with nothing to show for it
            print(f"[note] '{name}': {len(skipped)} file(s) outside this "
                  f"entry's glob: {skipped}")
        # In a shared folder, a file another entry claims by name and this one
        # does not is that entry's alone. A file NO entry claims by name still
        # goes to every entry, exactly as before: narrowing further would let a
        # renamed export sit unread, which is the failure the Budgets entry's
        # single-word pattern exists to prevent.
        others = sharing(entry)
        if others:
            theirs = [f for f in files if not matches(f["name"], entry)
                      and any(matches(f["name"], e) for e in others)]
            if theirs:
                print(f"[info] '{name}': {len(theirs)} file(s) left to the "
                      f"entr(ies) whose name_patterns claim them, not read as "
                      f"{entry['report_type']}")
                files = [f for f in files if f not in theirs]
        for f in files:
            take(entry, f, f"{name}/{f['_sub']}" if f.get("_sub") else name)

    # ---------------------------------------------------------------- pass 2
    # Any file in the drop tree that nobody claimed, matched on its own name.
    named = [e for e in cfg["subfolders"]
             if e.get("status") == "active" and e.get("name_patterns")]
    if named:
        rescued = ambiguous = 0
        for folder_name, folder_id in sorted(trees["reports"].items()):
            if folder_name in NEVER_SWEEP:
                print(f"[info] sweep skips '{folder_name}' (NEVER_SWEEP: an archive "
                      f"of superseded reports is not a misfile)")
                continue
            for f in _list_children(svc, folder_id):
                if f["mimeType"] == FOLDER_MIME or f["id"] in claimed:
                    continue
                f = with_extension(f)
                hits = [e for e in named if matches(f["name"], e)]
                # Entries that agree on report_type AND parser are the same claim
                # wearing two folder names (the funnel parses from two folders,
                # delinquency from two). Only a genuine disagreement is ambiguous.
                kinds = {(e["report_type"], e["parser"]) for e in hits}
                if not hits:
                    continue
                if len(kinds) > 1:
                    ambiguous += 1
                    print(f"[warn] '{folder_name}/{f['name']}' matches more than one "
                          f"report type ({sorted(k[0] for k in kinds)}) — not guessing; "
                          f"file it into the right folder or tighten name_patterns")
                    continue
                take(hits[0], f, folder_name, rescued=True)
                rescued += 1
        if rescued or ambiguous:
            print(f"[info] rescue sweep: {rescued} file(s) picked up outside their own "
                  f"folder, {ambiguous} ambiguous")
        else:
            print("[info] rescue sweep: nothing outside its own folder")

    json.dump(manifest, open("_downloads/manifest.json", "w"), indent=2)
    (n_dl, b_dl), (n_left, b_left) = tally["downloaded"], tally["left"]
    line = f"{n_dl} file(s) downloaded ({b_dl / 1e6:.1f} MB)"
    if cache is not None:
        line += (f"; {n_left} left in Drive ({b_left / 1e6:.1f} MB), their parse "
                 f"kept from an earlier run")
    print(f"\n{len(manifest)} file(s) in the manifest: {line}.")
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        try:
            with open(summary_file, "a") as fh:
                fh.write(f"**Drive fetch:** {line}\n\n")
        except OSError:
            pass


if __name__ == "__main__":
    main()
