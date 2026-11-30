"""
Guard tests for fetch_drive's two-pass routing.

Pass 1 reads each active entry's own folder, as it always has. Pass 2 sweeps the
rest of the drop tree for unclaimed files matching an entry's name_patterns, so a
report filed into the wrong folder still reaches its parser.

The second pass is the part that can do damage, and these tests are mostly about
what it must NOT touch:

  - Archive Reports. The owner archived a July rent roll there alongside four
    other July exports. Sweeping it would publish a seven-week-old rent roll as
    current. Excluded by tree AND by name, and both are tested.
  - A file two entries claim as different report types. Reported, never guessed.
  - A filename already downloaded, which would otherwise overwrite on disk and
    let the second parse win silently.
  - Files no parser can read (renewal trackers, prospect reports, box scores):
    they stay put and stay visible in the log.

Runs against a stubbed Drive mirroring the real 2026-08-31 layout -- no network,
no credentials, no fixtures.

Run: python scripts/test_fetch_sweep.py
"""

import json
import os
import pathlib
import shutil
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
FOLDER = "application/vnd.google-apps.folder"
FILE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _stub_google():
    """fetch_drive imports the Google client at module scope; it is never called."""
    for name in ("google", "google.oauth2", "googleapiclient",
                 "googleapiclient.discovery", "googleapiclient.http"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["google.oauth2"].service_account = types.SimpleNamespace(
        Credentials=types.SimpleNamespace(from_service_account_info=lambda *a, **k: None))
    sys.modules["googleapiclient.discovery"].build = lambda *a, **k: None
    sys.modules["googleapiclient.http"].MediaIoBaseDownload = object


def run(fd, tree, reports="R", reference=None, argv=None):
    """Run fetch_drive.main() against `tree` and return its manifest."""
    sys.argv = ["fetch_drive.py"] + list(argv or [])
    fd._service = lambda: None
    fd._list_children = lambda svc, pid, mime=None: [
        {"id": i, "name": n, "mimeType": m,
         "createdTime": "2026-09-01T10:00:00Z",
         "modifiedTime": "2026-09-01T10:00:00Z"}
        for m, n, i in tree.get(pid, [])]
    fd._download = lambda svc, fid, dest: (
        dest.parent.mkdir(parents=True, exist_ok=True), dest.write_text("stub"))
    os.environ["GDRIVE_FOLDER_ID"] = reports
    if reference:
        os.environ["GDRIVE_REFERENCE_FOLDER_ID"] = reference
    else:
        os.environ.pop("GDRIVE_REFERENCE_FOLDER_ID", None)
    shutil.rmtree("_downloads", ignore_errors=True)
    fd.main()
    return json.load(open("_downloads/manifest.json"))


# The drop tree as it really stood on 2026-08-31, plus the library.
LIVE = {
    "R": [(FOLDER, n, i) for n, i in [
        ("_Unsorted", "u"), ("Rent Roll", "rr"), ("T12 Expenses", "t12"),
        ("Delinquency", "dq"), ("EliseAI Reports", "el"),
        ("Concession Burnoff", "cb"), ("Residential AR Analytics", "ar"),
        ("Property Status", "ps"), ("Budgets", "bg")]],
    "L": [(FOLDER, "Building Info", "bi"), (FOLDER, "Archive Reports", "arch")],
    "t12": [(FILE, "12_Month_Statement_Accrual.xlsx", "t1")],
    "dq":  [(FILE, "Delinquency_8_1_2026.xls.xlsx", "d1")],
    "ar":  [(FILE, "2026-08-10 Delinquency_8_1_2026.xls.xlsx", "d3")],
    "el":  [(FILE, "leasing_funnel_report_2026-08-04.xlsx", "e1"),
            (FILE, "metrics-building-2026-08-31.csv", "e2")],
    "cb":  [(FILE, "2026-08-10 ConcessionBurnOff08_10_2026.xlsx", "c1")],
    "bi":  [(FILE, "UnitDirectory08_25_2026.xlsx", "b1")],
    # the owner grouped budgets by property one level down on 2026-09-16.
    # Those two files have since been moved back up into Budgets by hand, so
    # this is the shape the descent EXISTS for rather than today's Drive -- a
    # grouping nobody has to undo by hand the next time someone makes one.
    "bg": [(FOLDER, "Landing", "bgl")],
    "bgl": [(FILE, "Landing 2025 Resi Budget.xlsx", "g1"),
            (FILE, "Landing 2026 Resi Budget.xlsx", "g2")],
    "rr": [], "ps": [],
    # stranded in _Unsorted: two the pipeline can read, six it cannot
    "u": [(FILE, "2026-08-25 leasing_funnel_report_2026-08-25.xlsx", "f1"),
          (FILE, "2026-08-18 leasing_funnel_report_2026-08-18.xlsx", "f2"),
          (FILE, "2026-08-31 Landing 2025 Renewal Tracker - Full (40).xlsx", "f3"),
          (FILE, "2026-08-30 8.24-8.30 Prospect and applicant Report  (1).xlsx", "f4"),
          (FILE, "2026-08-31 Daily Report- Week Ending 8.30.26 (2).xlsx", "f5"),
          (FILE, "2026-08-29 Daily Tracker  (14) (1) (43).xlsx", "f6"),
          (FILE, "2026-08-31 BoxScoreSummary08_31_2026 - 30Days - The Landing.xlsx", "f7"),
          (FILE, "2026-08-31 rs_sql_JPM_Demographics_Combined - The Landing (3).xlsx", "f8")],
    # archived on purpose -- superseded copies of live report types
    "arch": [(FILE, "2026-07-14 RentRoll07_14_2026.xlsx", "a1"),
             (FILE, "2026-07-16 12_Month_Statement_rspalmas_accrual.xlsx", "a2"),
             (FILE, "2026-07-14 ConcessionBurnOff07_14_2026.xlsx", "a3")],
}

CHECKS = []


def check(label, cond):
    CHECKS.append((label, bool(cond)))
    print(f"   {'PASS' if cond else 'FAIL'} {label}")


def main():
    _stub_google()
    sys.path.insert(0, str(ROOT / "scripts"))
    import fetch_drive as fd                                    # noqa: E402
    # run() swaps these two for stubs; section 8 needs the real ones.
    real_list, real_download = fd._list_children, fd._download

    work = tempfile.mkdtemp()
    (pathlib.Path(work) / "config").symlink_to(ROOT / "config")
    os.chdir(work)

    print("1. the live layout: stranded reports rescued, archive untouched")
    man = run(fd, LIVE, reference="L")
    names = {e["name"] for e in man}
    rescued = {e["name"] for e in man if e.get("rescued_by_name")}

    check("both stranded funnel reports reach the pipeline",
          {"2026-08-25 leasing_funnel_report_2026-08-25.xlsx",
           "2026-08-18 leasing_funnel_report_2026-08-18.xlsx"} <= rescued)
    for archived in ("2026-07-14 RentRoll07_14_2026.xlsx",
                     "2026-07-16 12_Month_Statement_rspalmas_accrual.xlsx",
                     "2026-07-14 ConcessionBurnOff07_14_2026.xlsx"):
        check(f"archived {archived[:34]!r} stays archived", archived not in names)
    # Renewal Tracker and Daily Leasing Reports left this list on 2026-09-11,
    # when both got parsers: they are fetched now, and the check below asserts
    # that rather than just dropping them.
    check("reports with no parser are left where they are",
          not any(k in n for n in names for k in
                  ("Prospect", "Daily Tracker", "BoxScore", "Demographics")))
    check("a report type that has just been given a parser is fetched",
          any("Renewal Tracker" in n for n in names)
          and any("Daily Report" in n for n in names))
    check("nothing downloaded twice", len(man) == len(names))
    check("folder-pass files are not flagged as rescued",
          all(not e.get("rescued_by_name")
              for e in man if e["found_in"] != "_Unsorted"))
    check("the unit directory still comes from the reference tree",
          any(e["report_type"] == "unit_directory" and e["found_in"] == "Building Info"
              for e in man))
    # Budgets/Landing/ -- the owner groups a feed's files by property once
    # there is more than one building's worth. Both years have to arrive, or
    # the Budget vs Actual card's T12 window loses the months only the older
    # plan covers.
    budgets = {e["name"] for e in man if e["report_type"] == "budget"}
    check("a registered folder's subfolder is read as part of it",
          budgets == {"Landing 2025 Resi Budget.xlsx",
                      "Landing 2026 Resi Budget.xlsx"})
    check("a file found one level down says which subfolder it sat in",
          all(e["found_in"] == "Budgets/Landing"
              for e in man if e["report_type"] == "budget"))

    print("\n2. an archive inside the DROP tree is still never swept")
    man = run(fd, {"R": [(FOLDER, "Archive Reports", "arch"), (FOLDER, "Rent Roll", "rr")],
                   "arch": [(FILE, "2026-07-14 RentRoll07_14_2026.xlsx", "a1")],
                   "rr": []})
    check("NEVER_SWEEP holds even when the folder is in the drop tree", not man)

    print("\n3. the library is never swept, whatever its folders are called")
    # NEVER_SWEEP protects 'Archive Reports' by name. Tree scoping is what
    # protects everything ELSE the owner keeps in the library -- a folder named
    # anything at all, holding anything that happens to match a name pattern.
    # Without this check, removing the tree scoping still passes, because the
    # name guard covers for it.
    man = run(fd, {"R": [(FOLDER, "Rent Roll", "rr")], "rr": [],
                   "L": [(FOLDER, "Old Statements 2025", "old")],
                   "old": [(FILE, "12_Month_Statement_2025_superseded.xlsx", "o1")]},
              reference="L")
    check("a library folder with no special name is still not swept", not man)

    print("\n4. the descent into a registered folder is bounded")
    # An archive nested inside a live folder is still an archive. Without the
    # NEVER_SWEEP check in contents(), the July rent roll below is republished
    # as the current one -- the exact failure the sweep's tree scoping exists
    # to prevent, arriving through the folder pass instead.
    man = run(fd, {"R": [(FOLDER, "Rent Roll", "rr")],
                   "rr": [(FOLDER, "Archive Reports", "arch"),
                          (FILE, "RentRoll09_11_2026.xlsx", "r1")],
                   "arch": [(FILE, "2026-07-14 RentRoll07_14_2026.xlsx", "a1")]})
    check("an archive nested inside a live folder is not descended into",
          {e["name"] for e in man} == {"RentRoll09_11_2026.xlsx"})

    # Two levels, because that is what the groupings are. The comp exports are
    # grouped by market and then by which of the paired exports it is, so a
    # one-level walk reports Comps as empty while ninety files sit under it --
    # and reports it in silence, since the folder itself is registered and the
    # sweep only walks the drop tree's top level.
    # The archived folder below holds a SIMPLE export on purpose, so the two
    # protections are tested independently: the Full twin is kept out by the
    # entry's skip_subfolders and the archived one by NEVER_SWEEP, and removing
    # either guard fails only its own check.
    comps = {"R": [(FOLDER, "Comps", "cp")],
             "cp": [(FOLDER, "Oakland", "oak"), (FOLDER, "Archive", "carch")],
             "oak": [(FOLDER, "Simple", "osim"), (FOLDER, "Full", "oful")],
             "osim": [(FILE, "2026-09-21 HelloData - Simple - 335 Third Street.xlsx", "s1")],
             "oful": [(FILE, "2026-09-21 HelloData - Full - 335 Third Street.xlsx", "s2")],
             "carch": [(FOLDER, "Oakland - Simple", "oarch")],
             "oarch": [(FILE, "2026-08-04 HelloData - Simple - 335 Third Street.xlsx", "s3")]}
    man = run(fd, comps)
    check("a file two levels down is read",
          {e["name"] for e in man} ==
          {"2026-09-21 HelloData - Simple - 335 Third Street.xlsx"})
    check("a file two levels down says which path it sat in",
          [e["found_in"] for e in man] == ["Comps/Oakland/Simple"])
    # The archived vintages are the reason the descent is safe to lengthen at
    # all. They are real exports matching the entry's own patterns, one folder
    # away from the live ones, and republishing one would move the Market Comps
    # tab back to an August reading of the market.
    check("an Archive two levels down is not descended into",
          not any(e["name"].startswith("2026-08-04") for e in man))
    # skip_subfolders is not an archive guard: Comps/<market>/Full holds the
    # CURRENT formatted twin, filed there for people to open. No parser reads
    # it and it is 2-4 MB a file, so the fetch should not carry it.
    check("skip_subfolders keeps a live but unparsed subfolder out",
          not any(" - Full - " in e["name"] for e in man))

    # A fixed depth, not a recursion: anything deeper is a tree nobody
    # described, and walking it would eventually find somebody's archive under
    # a name NEVER_SWEEP does not know.
    man = run(fd, {"R": [(FOLDER, "Rent Roll", "rr")],
                   "rr": [(FOLDER, "2026", "y26")],
                   "y26": [(FOLDER, "Q3", "q3")],
                   "q3": [(FOLDER, "Sep", "sep")],
                   "sep": [(FILE, "RentRoll09_11_2026.xlsx", "r1")]})
    check("the descent stops at two levels", not man)

    print("\n4b. --only narrows the run to one feed")
    # The whole fetch has taken four and a half hours; the comp export arrives
    # several times a day. A scoped run is what lets a second schedule refresh
    # one feed without paying for the other twenty-eight.
    scoped = {"R": [(FOLDER, "Comps", "cp"), (FOLDER, "Rent Roll", "rr"),
                    (FOLDER, "Delinquency", "dq")],
              "cp": [(FILE, "2026-09-21 HelloData - Simple - 335 Third Street.xlsx", "s1")],
              "rr": [(FILE, "RentRoll09_11_2026.xlsx", "r1")],
              "dq": [(FILE, "Delinquency_8_1_2026.xls.xlsx", "d1")]}
    man = run(fd, scoped, argv=["--only", "market_comps"])
    check("--only fetches just that feed",
          {e["report_type"] for e in man} == {"market_comps"},
          )
    # Unscoped, the same tree brings back all three -- so the check above is
    # measuring the flag rather than a tree that only had comps in it.
    man = run(fd, scoped)
    check("...and the same tree unscoped brings back the others",
          {e["report_type"] for e in man} == {"market_comps", "rent_roll", "ar_analytics"})
    # A typo in the flag is a run that silently fetches nothing.
    try:
        run(fd, scoped, argv=["--only", "market_comp"])
        refused = False
    except SystemExit:
        refused = True
    check("a report type nothing declares is refused, not silently empty", refused)

    print("\n5. one filename, two report types -> reported, not guessed")
    real = json.loads((ROOT / "config" / "report_map.json").read_text())
    for e in real["subfolders"]:
        if e["report_type"] == "rent_roll":
            e["name_patterns"] = ["*delinquency*"]      # deliberate clash
    original = fd.json.load
    fd.json.load = lambda fh: (real if str(getattr(fh, "name", "")).endswith("report_map.json")
                               else original(fh))
    try:
        man = run(fd, {"R": [(FOLDER, "_Unsorted", "u"), (FOLDER, "Rent Roll", "rr"),
                             (FOLDER, "Delinquency", "dq")],
                       "u": [(FILE, "2026-08-31 Delinquency_odd.xlsx", "z1")],
                       "rr": [], "dq": []})
    finally:
        fd.json.load = original
    check("an ambiguous filename is refused", not man)

    print("\n6. the same filename in two folders does not overwrite on disk")
    man = run(fd, {"R": [(FOLDER, "Delinquency", "dq"), (FOLDER, "_Unsorted", "u")],
                   "dq": [(FILE, "Delinquency_8_1_2026.xls.xlsx", "d1")],
                   "u":  [(FILE, "Delinquency_8_1_2026.xls.xlsx", "d9")]})
    check("the duplicate name is skipped, the folder-pass copy kept", len(man) == 1)

    print("\n7. a shared folder hands each file to the entry that claims it by name")
    # Daily Leasing Reports as it stood on 2026-09-27: four families in one
    # folder, split by property below it. Before this, every file went to every
    # active entry, so each 5-6 MB Madelon daily report was loaded in full by the
    # renewal-tracker parser too -- part of what ran the build past six hours.
    claimed_by = {
        "renewal_tracker": ["2026-09-21 Landing 2025 Renewal Tracker - Full (47).xlsx",
                            "2026-09-21 Chorus 2026 Renewal Tracker.xlsx"],
        "daily_leasing_report": ["2026-09-26 9.26.26 - The Madelon - Daily Report .xlsx",
                                 "2026-09-21 Daily Report- Week Ending 9.20.26.xlsx",
                                 "2026-09-26 09.21.2026- 09.27.2026- Chorus - Daily Report (1).xlsx"],
    }
    nobody = ["2026-09-26 Renewals since 9.15.25 - (updated 9.26.26).xlsx",
              "2026-09-20 Daily Tracker  (14) (1) (75).xlsx",
              "2026-09-26 Prospect and Applicant Report 06.29.2026 - 09.27.2026 (2).xlsx",
              "2026-09-25 The Fitzgerald Daily Report - 9.25.26.xlsx",
              "2026-09-26 Daily Report Tracker - Landing 9.26.26.xlsx"]
    shared = {"R": [(FOLDER, "Daily Leasing Reports", "dl")],
              "dl": [(FOLDER, "The Madelon", "dlm"), (FOLDER, "The Landing", "dll")],
              "dlm": [(FILE, claimed_by["daily_leasing_report"][0], "s1")],
              "dll": [(FILE, claimed_by["renewal_tracker"][0], "s2")]}
    shared["dl"] += [(FILE, n, f"s{i}") for i, n in enumerate(
        claimed_by["renewal_tracker"][1:] + claimed_by["daily_leasing_report"][1:] + nobody, 3)]
    man = run(fd, shared)
    got = {}
    for e in man:
        got.setdefault(e["report_type"], set()).add(e["name"])
    for rt, own in claimed_by.items():
        other = [n for k, v in claimed_by.items() if k != rt for n in v]
        check(f"{rt} gets every file its own name_patterns claim",
              set(own) <= got.get(rt, set()))
        check(f"{rt} is not handed the files the other entry claims",
              not (set(other) & got.get(rt, set())))
    check("a file no entry claims by name still reaches every active entry, "
          "as before", all(set(nobody) <= got.get(rt, set()) for rt in claimed_by))
    check("nothing in the folder goes unread",
          {n for v in claimed_by.values() for n in v} | set(nobody)
          <= {e["name"] for e in man})

    print("\n9. a Drive name that has lost its extension still reaches its parser")
    # The Landing's rent roll of 2026-11-30 arrived named without ".xlsx".
    # The folder pass left it out on Rent Roll's *.xlsx glob, the sweep took it
    # on its name, and openpyxl refuses a path with no Excel extension -- so it
    # would have failed to parse with the rent roll a week stale on the page.
    bare = "2026-11-30 RentRoll11_30_2026 - Landing"
    man = run(fd, {"R": [(FOLDER, "Rent Roll", "rr"), (FOLDER, "_Unsorted", "u"),
                         (FOLDER, "Historical Tradeout Reports", "ht"),
                         (FOLDER, "EliseAI Reports", "el")],
                   "rr": [(FILE, bare, "n1")],
                   "u": [(FILE, "RentRoll11.30.2026 - Chorus", "n2")],
                   "ht": [(FILE, "LeaseTradeoutReport-Landing.XLS", "n3")],
                   "el": [("text/csv", "metrics-building-2026-11-30", "n4")]})
    by_id = {e["drive_id"]: e for e in man}
    rr = by_id.get("n1", {})
    check("a bare name in its own folder is taken by the folder pass",
          rr and not rr.get("rescued_by_name") and rr.get("report_type") == "rent_roll")
    check("...under the extension its Drive type implies, on disk too",
          rr.get("name") == bare + ".xlsx" and rr.get("path", "").endswith(bare + ".xlsx"))
    check("...and the manifest keeps the name Drive gave it",
          rr.get("drive_name") == bare)
    check("a dotted name with no real extension gets one too, in the sweep",
          by_id.get("n2", {}).get("name") == "RentRoll11.30.2026 - Chorus.xlsx"
          and by_id.get("n2", {}).get("rescued_by_name"))
    check("a name that already carries an extension is left alone, wrong or not",
          by_id.get("n3", {}).get("name") == "LeaseTradeoutReport-Landing.XLS"
          and "drive_name" not in by_id.get("n3", {}))
    check("a bare CSV is read as a .csv and claimed by the CSV entry",
          by_id.get("n4", {}).get("name") == "metrics-building-2026-11-30.csv"
          and by_id.get("n4", {}).get("report_type") == "bldg_metrics_csv")
    check("a type the pipeline has no extension for is left as Drive named it",
          fd.with_extension({"name": "notes", "mimeType": "application/octet-stream"})
          == {"name": "notes", "mimeType": "application/octet-stream"})

    print("\n8. a transient Drive error is retried, not fatal")
    # The real list and download calls, against a client that records what it
    # is asked. The library only retries a 500 or a 429 when num_retries says
    # so, and #111 died on one 500 because nothing did.
    asked = []

    class Request:
        def execute(self, **kw):
            asked.append(("list", kw))
            return {"files": [{"id": "f1", "name": "a.xlsx"}]}

    class Files:
        def list(self, **kw):
            return Request()

        def get_media(self, **kw):
            return "media"

    class Client:
        def files(self):
            return Files()

    class Download:
        def __init__(self, fh, req):
            self.chunks = 0

        def next_chunk(self, **kw):
            asked.append(("chunk", kw))
            self.chunks += 1
            return None, self.chunks == 3

    fd.MediaIoBaseDownload = Download
    got = real_list(Client(), "R")
    real_download(Client(), "f1", pathlib.Path(work) / "dl" / "a.xlsx")
    lists = [kw for what, kw in asked if what == "list"]
    chunks = [kw for what, kw in asked if what == "chunk"]
    check("every folder listing asks the client to retry",
          got and lists and all(kw.get("num_retries", 0) >= 3 for kw in lists))
    check("every download chunk asks the client to retry",
          len(chunks) == 3 and all(kw.get("num_retries", 0) >= 3 for kw in chunks))

    os.chdir(ROOT)
    shutil.rmtree(work, ignore_errors=True)

    failed = [label for label, ok in CHECKS if not ok]
    print()
    if failed:
        print(f"FAIL: {len(failed)} of {len(CHECKS)} check(s)")
        for label in failed:
            print(f"  - {label}")
        return 1
    print(f"PASS: {len(CHECKS)} checks — misfiled reports are rescued, and nothing "
          f"archived, ambiguous or duplicated is pulled in.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
