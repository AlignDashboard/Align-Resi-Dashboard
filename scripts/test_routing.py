"""
Guard tests for the Gmail -> Drive filing contract.

scripts/gmail_drive_filing.js decides which Drive folder a report lands in.
config/report_map.json decides which folder the pipeline reads. Nothing enforces
that the two agree, and when they disagree BOTH sides look healthy: Apps Script
creates any folder it is asked for, and fetch_drive just logs a folder it does
not recognise. The report simply never gets parsed.

That is what happened to the weekly EliseAI funnel -- filed to _Unsorted for six
weeks because no pattern matched "leasing_funnel_report_<date>.xlsx" -- and what
would have happened the first time an AIRM or work-order report arrived, since
those two rules named folders ("AIRM/Yardi Rev Management") that do not exist.

Checks, all fixture-free:

  - every routing rule's folder is a drive_folder in report_map.json
  - the script's EXTERNAL_FOLDERS and report_map's "tree": "reference" name the
    same folders -- the two ways of saying "this one is not in the drop tree"
  - report_map folders with no rule are reported (a report nothing files there)
  - no folder name contains "/" (legal in Drive, so it fails silently)
  - every file_glob starts with "*" (the filer prefixes the arrival date)
  - real report filenames, verbatim from Drive, route where they belong
  - a file that is filed correctly today does not move
  - a file the filer routes to an ACTIVE folder is one that folder's entry can
    actually claim, by file_glob or name_patterns. Routing a report correctly
    and then never reading it is the same silent failure wearing a tidier
    Drive -- see check 10.
  - monthly reports file by building and then by the month they cover. The
    month is read from the name by a function rather than matched in a table,
    so those cases run the script itself in node instead of a mirror of it --
    see checks 7d and 7e.

Run: python scripts/test_routing.py
"""

import fnmatch
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "gmail_drive_filing.js"
REPORT_MAP = ROOT / "config" / "report_map.json"

UNSORTED = "_Unsorted"


# --------------------------------------------------------------------------
# Read ROUTING_RULES out of the Apps Script, so the test reads the same source
# of truth that gets pasted into script.google.com -- not a copy that can drift.
# --------------------------------------------------------------------------

def load_rules():
    text = SCRIPT.read_text()
    block = re.search(r"const ROUTING_RULES = \[(.*?)\n\];", text, re.S)
    if not block:
        sys.exit("FAIL: could not find ROUTING_RULES in " + str(SCRIPT))

    rules = []
    for m in re.finditer(r"\{\s*folder:\s*'((?:[^'\\]|\\.)*)'\s*,\s*patterns:\s*\[(.*?)\]\s*\}",
                         block.group(1), re.S):
        folder = m.group(1)
        patterns = re.findall(r"/((?:[^/\\]|\\.)+)/", m.group(2))
        rules.append((folder, patterns))
    if not rules:
        sys.exit("FAIL: ROUTING_RULES parsed to nothing -- has the format changed?")
    return rules


def load_external():
    """Folder names the script resolves by absolute ID (outside the drop tree)."""
    text = SCRIPT.read_text()
    block = re.search(r"const EXTERNAL_FOLDERS = \{(.*?)\n\};", text, re.S)
    if not block:
        sys.exit("FAIL: could not find EXTERNAL_FOLDERS in " + str(SCRIPT))
    return dict(re.findall(r"'((?:[^'\\]|\\.)*)'\s*:\s*'((?:[^'\\]|\\.)*)'",
                           block.group(1)))


def load_property_words():
    """PROPERTY_WORDS from the Apps Script -- stripped before naming a report type."""
    text = SCRIPT.read_text()
    block = re.search(r"const PROPERTY_WORDS = \[(.*?)\n\];", text, re.S)
    if not block:
        sys.exit("FAIL: could not find PROPERTY_WORDS in " + str(SCRIPT))
    return re.findall(r'"((?:[^"\\]|\\.)*)"', block.group(1))


def load_table(name):
    """A {folder, words} table out of the Apps Script.

    PROPERTY_FOLDERS, COMP_MARKETS and COMP_KINDS are one shape matched by one
    function over there, so they are one reader here. A table that stops
    parsing is a hard exit rather than an empty result: a silent [] would make
    every subpath check below pass by measuring nothing.

    A table built by joining others (MONTHLY_BUILDINGS is PROPERTY_FOLDERS and
    OTHER_BUILDINGS) is read as the join, in the same order the script uses.
    """
    joined = re.search(r"const " + name + r" = ([A-Z_]+)\.concat\(([A-Z_,\s]+)\);",
                       SCRIPT.read_text())
    if joined:
        out = load_table(joined.group(1))
        for part in re.findall(r"[A-Z_]+", joined.group(2)):
            out = out + load_table(part)
        return out
    block = re.search(r"const " + name + r" = \[(.*?)\n\];", SCRIPT.read_text(), re.S)
    if not block:
        sys.exit(f"FAIL: could not find {name} in {SCRIPT}")
    out = [(m.group(1), re.findall(r'"([^"]+)"', m.group(2)))
           for m in re.finditer(r'\{\s*folder:\s*"([^"]+)"\s*,\s*words:\s*\[(.*?)\]\s*\}',
                                block.group(1), re.S)]
    if not out:
        sys.exit(f"FAIL: {name} parsed to nothing -- has the format changed?")
    return out


def load_split_inside():
    """SPLIT_INSIDE: which category folders are split inside, and by what.

    Each segment is a table (an UPPER_CASE name) or a function that reads the
    segment from the name (camelCase, e.g. reportMonthFor_); see is_table."""
    block = re.search(r"const SPLIT_INSIDE = \{(.*?)\n\};", SCRIPT.read_text(), re.S)
    if not block:
        sys.exit("FAIL: could not find SPLIT_INSIDE in " + str(SCRIPT))
    out = {m.group(1): re.findall(r"[A-Za-z_][A-Za-z0-9_]*", m.group(2))
           for m in re.finditer(r'"([^"]+)":\s*\[([^\]]*)\]', block.group(1))}
    if not out:
        sys.exit("FAIL: SPLIT_INSIDE parsed to nothing -- has the format changed?")
    return out


def is_table(segment):
    """A {folder, words} table, as opposed to a function of the name."""
    return segment.isupper()


# Runs the script's own subpathFor_ on each [target, filename] pair. The
# script defines constants and functions at the top level and touches no Apps
# Script service until a function is called, so it loads in a bare context.
NODE_SUBPATHS = r"""
const fs = require("fs"), vm = require("vm");
const ctx = vm.createContext({ Logger: { log() {} } });
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), ctx);
const cases = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(cases.map(c => ctx.subpathFor_(c[0], c[1]))));
"""


def js_subpaths(cases):
    """subpathFor_() itself, run in node, for a split with a derived segment.

    A month is computed from the name, not looked up, so there is no table to
    mirror here -- and a second implementation of the month rules would be a
    second place for them to be wrong. Returns {(target, filename): subpath},
    or a string saying why node could not answer, which the caller fails on:
    a check that quietly skips measures nothing.
    """
    if not cases:
        return {}
    node = shutil.which("node")
    if not node:
        return "node is not installed"
    run = subprocess.run([node, "-e", NODE_SUBPATHS, str(SCRIPT)],
                         input=json.dumps(cases), capture_output=True, text=True,
                         timeout=60)
    if run.returncode != 0:
        lines = run.stderr.strip().splitlines() or ["?"]
        return "node failed: " + next((l for l in lines if "Error" in l), lines[-1]).strip()
    return {tuple(c): got for c, got in zip(cases, json.loads(run.stdout))}


def subpath(target, filename, split, tables):
    """Mirror of subpathFor_(): [] when the folder is not split, None when it
    is and the filename does not say where the file goes."""
    names = split.get(target)
    if not names:
        return []
    hay = str(filename or "").lower()
    segs = []
    for n in names:
        hit = next((folder for folder, words in tables[n]
                    if any(w.lower() in hay for w in words)), None)
        if hit is None:
            return None
        segs.append(hit)
    return segs


# Real filenames, and where inside their category folder they belong.
# None means "its name does not say" -- the top of the category folder, never a
# guess. A partial read counts as not saying: a comp export filed under its
# market alone would read as the whole of that market.
SPLIT_CASES = [
    ("2026-09-21 HelloData - Simple - 335 Third Street (3).xlsx",
     "Comps", ["Oakland", "Simple"]),
    ("2026-09-21 HelloData - Full - 335 Third Street.xlsx",
     "Comps", ["Oakland", "Full"]),
    ("HelloData - Simple - Align San Francisco Comps (Mid Market, Mission, "
     "Dogpatch_Mission Bay).xlsx", "Comps", ["San Francisco", "Simple"]),
    ("2026-09-18 HelloData - Full - Align San Francisco Comps (Mid Market, "
     "Mission, Dogpatch_Mission Bay).xlsx", "Comps", ["San Francisco", "Full"]),
    # A submarket nobody has listed. Top of Comps, where the fetch still reads
    # it -- the pipeline never cared which folder a report sits in.
    ("2026-09-22 HelloData - Simple - Align Berkeley Comps.xlsx", "Comps", None),
    # The market reads and the kind does not, which is the partial case.
    ("2026-09-22 HelloData Oakland comps export.xlsx", "Comps", None),
    # A11's own split, unchanged by the generalisation.
    ("2026-09-21 Daily Report- Week Ending 9.20.26 - The Madelon.xlsx",
     "Daily Leasing Reports", ["Madelon"]),
    # The renewal tracker and the Landing daily tracker name their building as
    # a bare "Landing". Until C10 closed (2026-09-23) the master's words were
    # only "The Landing" and ".Landing", so both families filed at the TOP of
    # the folder. "Landing" is now an alias in properties.json, which also
    # feeds the report-type stripper and the comp parser's Align exclusion.
    ("2026-08-31 Landing 2025 Renewal Tracker - Full (40).xlsx",
     "Daily Leasing Reports", ["The Landing"]),
    ("2026-09-22 Daily Report Tracker - Landing 9.22.26.xlsx",
     "Daily Leasing Reports", ["The Landing"]),
    # Rent Roll and Delinquency split by property too (2026-09-23). Yardi's roll
    # names no property in its filename, so it stays at the top rather than
    # being guessed into a building.
    ("RentRoll09_11_2026.xlsx", "Rent Roll", None),
    ("2026-09-21 rs_rp_DelinquencySummaryReport - Chorus.xlsx",
     "Delinquency", ["Chorus"]),
    ("2026-08-31 rs_rp_DelinquencySummaryReport - The Landing.xlsx",
     "Delinquency", ["The Landing"]),
    ("2026-09-21 Delinquency Notes - 09.21.2026.xlsx", "Delinquency", None),
    ("2026-09-23 Residential AR Aging - Chorus.xlsx",
     "Residential AR Analytics", ["Chorus"]),
    # A folder nobody splits.
    ("12_Month_Budget_Accrual.xlsx", "Budgets", []),
    # Monthly Reports (2026-12-07): building, then the month the report
    # covers -- run through the script itself, since the month is computed.
    # Real names, as filed (the billing statement's loan number replaced). A
    # spelled month alone takes its year from the filer's arrival prefix: an
    # October report that arrived in November.
    ("2026-11-13 The Landing - Oct Month End Report.pdf",
     "Monthly Reports", ["The Landing", "2026-10"]),
    ("2026-09-15 The Landing-Aug- Month end Report.pdf",
     "Monthly Reports", ["The Landing", "2026-08"]),
    ("2026-09-15 08.26 Chorus Monthly Report Bank Recs.pdf",
     "Monthly Reports", ["Chorus", "2026-08"]),
    ("2026-11-13 10.26 Chorus Monthly Report Without Bank Recs.pdf",
     "Monthly Reports", ["Chorus", "2026-10"]),
    # Ansel is not in the property master; OTHER_BUILDINGS carries it.
    ("2026-11-06 Ansel - September 2026 Monthly Report Package.pdf",
     "Monthly Reports", ["Ansel", "2026-09"]),
    ("2026-10-09 Landing Distribution Workbook 09.26 SEPT.xlsx",
     "Monthly Reports", ["The Landing", "2026-09"]),
    ("2026-10-19 Landing_Oct_26_Monthly_Accrual_Workbook_UPDATED.xlsx",
     "Monthly Reports", ["The Landing", "2026-10"]),
    # The "Jan" is not the month: the workpaper runs to 11/30/26, and the full
    # date beside the word is what the name actually says.
    ("2026-12-04 Landing Real Estate Tax schedule- Jan 11.17.26.xlsx",
     "Monthly Reports", ["The Landing", "2026-11"]),
    # Names that do not say. A month but no building, a building but no month,
    # neither: all three land at the top, the partial ones included.
    ("2026-10-09 Billing__123456789__2026__Sep.PDF", "Monthly Reports", None),
    ("2026-10-16 Landing Real Estate Tax schedule.xlsx", "Monthly Reports", None),
    ("2026-11-12 RE tax and Insurance schedule.xlsx", "Monthly Reports", None),
    # A spelled month alone and no arrival to give it a year.
    ("The Landing - Oct Month End Report.pdf", "Monthly Reports", None),
    # Shapes no real file has yet. December's report arriving in January is
    # last year's; a two-digit year counts only beside its arrival; a year and
    # month in digits; a spelled month inside "Nov 2026"; the Fitzgerald.
    ("2027-01-08 The Landing - Dec Month End Report.pdf",
     "Monthly Reports", ["The Landing", "2026-12"]),
    ("2026-12-01 Landing Oct 15 Query Supports.xlsx",
     "Monthly Reports", ["The Landing", "2026-10"]),
    ("2026-12-01 Chorus Monthly Report 2026-11.pdf",
     "Monthly Reports", ["Chorus", "2026-11"]),
    ("2026-12-01 Fitzgerald Monthly Report Package Nov 2026.pdf",
     "Monthly Reports", ["The Fitzgerald", "2026-11"]),
]


AUTO_EXTS = ("xlsx", "xls", "csv", "pdf", "docx", "doc")
AUTO_FILLER = r"(?:^|\s)(week ending|weekending|as of|since|thru|through|updated|copy of)(?=\s|$)"


def report_type(filename, words):
    """Mirror of reportTypeFor_() in the Apps Script. '' means 'cannot name it'."""
    s = str(filename or "")
    for _ in range(3):
        m = re.search(r"\.([A-Za-z0-9]+)$", s)
        if m and m.group(1).lower() in AUTO_EXTS:
            s = s[:m.start()]
        else:
            break
    s = re.sub(r"^\d{4}-\d{2}-\d{2}\s+", "", s)
    s = re.sub(r"\([^)]*\d[^)]*\)", " ", s)
    s = re.sub(r"_+", " ", s)
    s = re.sub(r"([A-Za-z])(\d)", r"\1 \2", s)
    s = re.sub(r"\b\d+\s*Days?\b", " ", s, flags=re.I)
    for w in words:
        s = re.sub(r"\b" + re.escape(w) + r"\b", " ", s, flags=re.I)
    for _ in range(3):
        s = re.sub(r"\b\d{1,4}[._\-/]\d{1,2}(?:[._\-/]\d{1,4})?\b", " ", s)
    s = re.sub(r"\b\d{1,8}\b", " ", s)
    s = re.sub(r"\s*[-\u2013\u2014]+\s*", " ", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" -\u2013\u2014_.")
    s = re.sub(AUTO_FILLER, " ", s, flags=re.I)
    s = re.sub(r"\s{2,}", " ", s).strip(" -\u2013\u2014_.")
    if len(s) < 4 or not re.search(r"[A-Za-z]{3}", s):
        return ""
    return s[:60].rstrip(" -\u2013\u2014_.")


def normalize(s):
    """Mirror of normalize_() in the Apps Script."""
    return re.sub(r"[\s_\-.]", "", (s or "").lower())


def route(filename, rules, subject=""):
    """Mirror of routeFor_() in the Apps Script. First match wins."""
    for hay in (normalize(filename), normalize(subject)):
        if not hay:
            continue
        for folder, patterns in rules:
            for p in patterns:
                if re.search(p, hay):
                    return folder
    return UNSORTED


# --------------------------------------------------------------------------
# Real filenames, copied verbatim from Drive on 2026-08-31, and the folder each
# belongs in. Add a line here whenever a new report shape starts arriving.
# --------------------------------------------------------------------------

# Filenames no routing rule claims, and the folder each should make for itself.
# "" means the name cannot be derived and the file belongs in _Unsorted.
NEW_TYPE_CASES = [
    ("2026-09-05 AP Aging Detail 09_05_2026 - Chorus.xlsx",        "AP Aging Detail"),
    ("2026-09-05 WorkOrder Summary - The Madelon (2).xlsx",        "WorkOrder Summary"),
    ("2026-09-05 8.24-8.30 Prospect and applicant Report  (1).xlsx", "Prospect and applicant Report"),
    ("2026-09-05 BoxScoreSummary09_05_2026 - 30Days - The Landing.xlsx", "BoxScoreSummary"),
    ("2026-09-05 BoxScoreSummary09_05_2026 - 60Days - The Landing.xlsx", "BoxScoreSummary"),
    # three spellings of one report must land on one folder, not three
    ("2026-09-05 8.30.26 - The Madelon - Daily Report.xlsx",        "Daily Report"),
    ("2026-09-05 08.24.2026- 08.30.2026- Chorus - Daily Report (3).xlsx", "Daily Report"),
    ("2026-09-05 Daily Report- Week Ending 8.30.26 (2).xlsx",       "Daily Report"),
    # nothing nameable survives the date, the copy suffix and the property name
    ("2026-09-05 (2).xlsx",                                        ""),
    ("2026-09-05 2026.xlsx",                                       ""),
    ("2026-09-05 The Landing.xlsx",                                ""),
    ("2026-09-05 08_31_2026.xlsx",                                 ""),
    # these two exist to exercise the "too short to be a name" floor itself:
    # both leave a real remnant, and both must still be refused
    ("2026-09-05 Ops.xlsx",                                        ""),
    ("2026-09-05 A B C - Chorus.xlsx",                             ""),
]

CASES = [
    # (filename, folder it must reach)
    ("2026-08-25 leasing_funnel_report_2026-08-25.xlsx",            "EliseAI Reports"),
    ("2026-08-18 leasing_funnel_report_2026-08-18.xlsx",            "EliseAI Reports"),
    ("leasing_funnel_report_2026-08-04.xlsx",                       "EliseAI Reports"),
    ("2026-08-31 Landing 2025 Renewal Tracker - Full (40).xlsx",    "Daily Leasing Reports"),
    ("2026-08-30 Renewals since 9.15.25 - (updated 8.30.26).xlsx",  "Daily Leasing Reports"),
    ("2026-08-31 BoxScoreSummary08_31_2026 - 30Days - The Landing.xlsx", "Property Status"),
    ("2026-08-31 BoxScoreSummary08_31_2026 - 60Days - The Landing.xlsx", "Property Status"),
    ("2026-08-30 8.24-8.30 Prospect and applicant Report  (1).xlsx", "Daily Leasing Reports"),
    ("2026-08-31 Daily Report- Week Ending 8.30.26 (2).xlsx",       "Daily Leasing Reports"),
    ("2026-08-30 8.30.26 - The Madelon - Daily Report.xlsx",        "Daily Leasing Reports"),
    ("2026-08-28 08.24.2026- 08.30.2026- Chorus - Daily Report (3).xlsx", "Daily Leasing Reports"),
    ("2026-08-29 Daily Tracker  (14) (1) (43).xlsx",                "Daily Leasing Reports"),
    ("2026-08-31 rs_sql_JPM_Demographics_Combined - The Landing (3).xlsx", "Demographics"),
    ("UnitDirectory08_25_2026.xlsx",                                "Building Info"),
    ("2026-08-26 UnitDirectory08_25_2026.xlsx",                     "Building Info"),
    ("12_Month_Budget_Accrual.xlsx",                                "Budgets"),
    ("2026-09-03 12_Month_Budget_Accrual.xlsx",                     "Budgets"),
    # Hand-uploaded on 2026-09-16, named nothing like the Yardi export. The
    # filer's /budget/ rule always routed these; it was the PIPELINE that could
    # not claim them -- see the name_patterns check below.
    ("Landing 2026 Resi Budget.xlsx",                               "Budgets"),
    # Yardi names this one .XLS and writes an .xlsx; the folder entry's
    # file_glob is "*" so the pipeline claims it whatever it is called.
    ("LeaseTradeoutReport-Landing.XLS",                             "Historical Tradeout Reports"),
    ("2026-09-17 LeaseTradeoutReport-Landing.XLS",                  "Historical Tradeout Reports"),
    ("Landing 2025 Resi Budget.xlsx",                               "Budgets"),
    # The HelloData comp export arrives as a pair. Both belong in Comps and
    # both must be CLAIMABLE by its entry (check 10) -- the pipeline reads the
    # Simple one and skips the Full one by name of its own layout, which is a
    # parser decision rather than a routing one.
    ("2026-09-18 HelloData - Simple - Align San Francisco Comps (Mid Market, Mission, Dogpatch_Mission Bay).xlsx", "Comps"),
    ("2026-09-18 HelloData - Full - Align San Francisco Comps (Mid Market, Mission, Dogpatch_Mission Bay).xlsx",   "Comps"),
    # Monthly report packages and the month-end workpapers sent with them,
    # verbatim from Drive on 2026-12-07 but for the loan number in the billing
    # statement's name, which is replaced. Each made a folder of its own until
    # the Monthly Reports rule (C12); the split inside is check 7d's.
    ("2026-11-13 The Landing - Oct Month End Report.pdf",           "Monthly Reports"),
    ("2026-09-15 The Landing-Aug- Month end Report.pdf",            "Monthly Reports"),
    ("2026-10-14 09.26 Chorus Monthly Report Bank Recs.pdf",        "Monthly Reports"),
    ("2026-10-14 09.26 Chorus Monthly Report Without Bank Recs.pdf", "Monthly Reports"),
    ("2026-11-23 Ansel - October 2026 Monthly Report Package.pdf",  "Monthly Reports"),
    ("2026-10-19 Landing_Oct_26_Monthly_Accrual_Workbook_UPDATED.xlsx", "Monthly Reports"),
    ("2026-12-01 Landing Oct 26 Query Supports.xlsx",               "Monthly Reports"),
    ("2026-10-09 Landing Distribution Workbook 09.26 SEPT.xlsx",    "Monthly Reports"),
    ("2026-10-21 ACCOUNTING_VIEW_Oct_2026.xlsx",                    "Monthly Reports"),
    ("2026-10-13 RE tax schedule Sept.xlsx",                        "Monthly Reports"),
    ("2026-11-13 Accrued RE Tax Schedule.xlsx",                     "Monthly Reports"),
    ("2026-11-12 RE tax and Insurance schedule.xlsx",               "Monthly Reports"),
    ("2026-12-04 Landing Real Estate Tax schedule- Jan 11.17.26.xlsx", "Monthly Reports"),
    ("2026-10-09 Billing__123456789__2026__Sep.PDF",                "Monthly Reports"),
    ("2026-10-09 Bank Activity 8th Oct.pdf",                        "Monthly Reports"),
    # already filed correctly today -- these must not move
    ("12_Month_Statement_Accrual.xlsx",                             "T12 Expenses"),
    ("2026-07-16 12_Month_Statement_rs335_accrual.xlsx",            "T12 Expenses"),
    ("2026-08-10 ConcessionBurnOff08_10_2026.xlsx",                 "Concession Burnoff"),
    ("Delinquency_8_1_2026.xls.xlsx",                               "Delinquency"),
    ("2026-08-31 rs_rp_DelinquencySummaryReport - The Landing.xlsx", "Delinquency"),
    ("2026-07-14 RentRoll07_14_2026.xlsx",                          "Rent Roll"),
]


def main():
    rules = load_rules()
    external = load_external()
    cfg = json.loads(REPORT_MAP.read_text())
    mapped = {e["drive_folder"] for e in cfg["subfolders"]}
    rule_folders = [f for f, _ in rules]
    failures = []

    print(f"1. rule folders are known to the pipeline ({len(rules)} rule(s))")
    for folder in rule_folders:
        if folder in mapped:
            print(f"   PASS {folder!r}")
        else:
            print(f"   FAIL {folder!r} is not a drive_folder in report_map.json")
            failures.append(f"unmapped rule folder {folder!r}")

    print("\n2. pipeline folders that no rule files anything into")
    orphans = sorted(mapped - set(rule_folders))
    for folder in orphans:
        # Not a failure: a folder can be filled by hand or by another feed.
        # It IS worth seeing, because it usually means a missing rule.
        print(f"   note {folder!r} has no routing rule")
    if not orphans:
        print("   (none)")

    print("\n3. folder names Drive would accept but the pipeline would not")
    for folder in rule_folders:
        if "/" in folder:
            print(f"   FAIL {folder!r} contains '/' -- Drive allows it, so this "
                  f"silently creates a second folder")
            failures.append(f"slash in folder name {folder!r}")
    if not any("/" in f for f in rule_folders):
        print("   PASS no rule folder contains '/'")

    print("\n4. every file_glob tolerates the filer's date prefix")
    for e in cfg["subfolders"]:
        glob = e.get("file_glob") or "*"
        if glob.startswith("*"):
            print(f"   PASS {e['drive_folder']!r:32} {glob}")
        else:
            print(f"   FAIL {e['drive_folder']!r:32} {glob} -- would skip "
                  f"'<date> {glob.lstrip('*')}'")
            failures.append(f"anchored glob {glob!r} for {e['drive_folder']!r}")

    print("\n5. the two ways of saying \"not in the drop tree\" agree")
    trees = {}
    for e in cfg["subfolders"]:
        tree = e.get("tree", "reports")
        if tree not in ("reports", "reference"):
            print(f"   FAIL {e['drive_folder']!r} has tree {tree!r} -- "
                  f"fetch_drive knows only 'reports' and 'reference'")
            failures.append(f"unknown tree {tree!r} for {e['drive_folder']!r}")
        trees.setdefault(e["drive_folder"], set()).add(tree)
    referenced = {f for f, ts in trees.items() if "reference" in ts}
    for folder in sorted(set(external) | referenced):
        in_script = folder in external
        in_map = folder in referenced
        if in_script and in_map:
            print(f"   PASS {folder!r} external in both (script property "
                  f"{external[folder]})")
        elif in_script:
            print(f"   FAIL {folder!r} is EXTERNAL_FOLDERS in the script but not "
                  f'"tree": "reference" in report_map -- the fetcher would look '
                  f"for it in the drop tree")
            failures.append(f"{folder!r} external in script only")
        else:
            print(f"   FAIL {folder!r} is \"tree\": \"reference\" in report_map but "
                  f"not EXTERNAL_FOLDERS in the script -- the filer would create a "
                  f"second copy inside the drop tree")
            failures.append(f"{folder!r} reference in report_map only")
    for folder, ts in sorted(trees.items()):
        if ts == {"reports"} and folder in external:
            failures.append(f"{folder!r} split across trees")

    print(f"\n6. real filenames route where they belong ({len(CASES)} case(s))")
    for name, want in CASES:
        got = route(name, rules)
        if got == want:
            print(f"   PASS {want:24} <- {name[:56]}")
        else:
            print(f"   FAIL {name!r}\n        wanted {want!r}, got {got!r}")
            failures.append(f"{name!r} routed to {got!r}, wanted {want!r}")

    words = load_property_words()

    print("\n7. PROPERTY_WORDS still matches config/properties.json")
    props = json.loads((ROOT / "config" / "properties.json").read_text())["properties"]
    expected = ({a for x in props for a in x.get("aliases", [])}
                | {x["name"] for x in props}
                | {c for x in props for c in x.get("codes", [])})
    missing, extra = expected - set(words), set(words) - expected
    if missing:
        print(f"   FAIL {len(missing)} name(s) in properties.json are not in the script: "
              f"{sorted(missing)[:6]}")
        failures.append("PROPERTY_WORDS is missing names from properties.json")
    if extra:
        print(f"   FAIL the script strips {len(extra)} name(s) properties.json does not "
              f"know: {sorted(extra)[:6]}")
        failures.append("PROPERTY_WORDS has names properties.json does not")
    if not missing and not extra:
        print(f"   PASS all {len(words)} names, aliases and codes agree")

    print("\n7b. PROPERTY_FOLDERS still matches config/properties.json (A11)")
    # The per-property split inside Daily Leasing Reports is generated from the
    # property master, and has the same failure mode PROPERTY_WORDS has: a
    # building added to properties.json and not here files at the top of the
    # category folder for ever, which looks like a report that simply has no
    # property in its name.
    pf_block = re.search(r"const PROPERTY_FOLDERS = \[(.*?)\n\];",
                         SCRIPT.read_text(), re.S)
    if not pf_block:
        print("   FAIL PROPERTY_FOLDERS not found in the script")
        failures.append("PROPERTY_FOLDERS missing")
    else:
        folders = set(re.findall(r"folder:\s*\"([^\"]+)\"", pf_block.group(1)))
        want = {x["name"] for x in props}
        miss, extra2 = want - folders, folders - want
        if miss or extra2:
            print(f"   FAIL properties without a folder: {sorted(miss)[:6]}; "
                  f"folders with no property: {sorted(extra2)[:6]}")
            failures.append("PROPERTY_FOLDERS disagrees with properties.json")
        else:
            print(f"   PASS all {len(folders)} properties have a subfolder name")
        # Every word the split matches on must be one the master knows, or a
        # file routes to a building on the strength of a string nothing owns.
        pf_words = set(re.findall(r"\"([^\"]+)\"", pf_block.group(1))) - folders
        stray = pf_words - expected
        if stray:
            print(f"   FAIL the split matches on {len(stray)} word(s) properties.json "
                  f"does not know: {sorted(stray)[:6]}")
            failures.append("PROPERTY_FOLDERS matches on unknown words")
        else:
            print(f"   PASS all {len(pf_words)} match words come from the master")

    print("\n7c. the leasing families share one folder, Demographics does not (A11)")
    # load_rules yields (folder, [pattern, ...]) tuples, not dicts.
    fam = {folder for folder, pats in rules
           if any(k in str(pats) for k in
                  ("renewal", "prospect", "dailyreport", "dailytracker"))}
    demo = {folder for folder, pats in rules if "demographic" in str(pats)}
    if fam == {"Daily Leasing Reports"} and demo == {"Demographics"}:
        print("   PASS four leasing families -> Daily Leasing Reports; "
              "Demographics kept separate")
    else:
        print(f"   FAIL leasing families route to {sorted(fam)}, demographics to "
              f"{sorted(demo)}")
        failures.append("the A11 folder merge is not in place")

    print(f"\n7d. files land in the right subfolder ({len(SPLIT_CASES)} case(s))")
    split = load_split_inside()
    tables = {n: load_table(n) for ns in split.values() for n in ns if is_table(n)}
    # A split with a computed segment runs through the script itself.
    derived = {t for t, ns in split.items() if not all(is_table(n) for n in ns)}
    from_js = js_subpaths([[t, f] for f, t, _ in SPLIT_CASES if t in derived])
    if isinstance(from_js, str):
        print(f"   FAIL cannot check the {sorted(derived)} split: {from_js}")
        failures.append("the computed split was not checked: " + from_js)
        from_js = {}
    for filename, target, want in SPLIT_CASES:
        if target in derived:
            if (target, filename) not in from_js:
                continue                      # already failed above
            got = from_js[(target, filename)]
        else:
            got = subpath(target, filename, split, tables)
        if got == want:
            where = ("/".join([target] + got) if got
                     else target + (" (top level)" if want is None else ""))
            print(f"   PASS {where} <- {filename[:58]}")
        else:
            print(f"   FAIL {filename}: wanted {want}, got {got}")
            failures.append(f"{filename} does not split where it should")

    # A folder SPLIT_INSIDE names but no rule routes to is a split that never
    # runs, and looks exactly like one that does.
    stray_split = set(split) - {folder for folder, _ in rules}
    if stray_split:
        print(f"   FAIL SPLIT_INSIDE names folders no rule routes to: "
              f"{sorted(stray_split)}")
        failures.append("SPLIT_INSIDE names a folder no rule uses")
    else:
        print(f"   PASS all {len(split)} split folders are rule targets")

    # The cross-file contract. The filer files N levels down; fetch_drive walks
    # MAX_SUBFOLDER_DEPTH. Add a third table to a split and every file under it
    # is filed correctly and never read again, with nothing to say so.
    depth = re.search(r"^MAX_SUBFOLDER_DEPTH = (\d+)",
                      (ROOT / "scripts" / "fetch_drive.py").read_text(), re.M)
    deepest = max((len(ns) for ns in split.values()), default=0)
    if not depth:
        print("   FAIL MAX_SUBFOLDER_DEPTH not found in fetch_drive.py")
        failures.append("MAX_SUBFOLDER_DEPTH missing")
    elif deepest > int(depth.group(1)):
        print(f"   FAIL the filer files {deepest} level(s) down; fetch_drive walks "
              f"{depth.group(1)}")
        failures.append("the split is deeper than the fetch descends")
    else:
        print(f"   PASS the deepest split is {deepest} level(s); fetch_drive walks "
              f"{depth.group(1)}")

    # A '/' in any of these names is a Drive folder name, not a path -- the same
    # accident check 2 catches in a rule's own folder.
    slashed = [f for t in tables.values() for f, _ in t if "/" in f] + \
              [f for f in split if "/" in f]
    if slashed:
        print(f"   FAIL a subfolder name contains '/': {slashed}")
        failures.append("a subfolder name contains a slash")
    else:
        print("   PASS no subfolder name contains a slash")

    print("\n7e. Monthly Reports names every building once, and claims only monthly reports")
    # The building list is the master's PROPERTY_FOLDERS followed by
    # OTHER_BUILDINGS -- buildings with monthly reports and no pipeline feed.
    # One of those joining the master would leave it named twice, and the
    # master's spelling would quietly win.
    monthly = load_table("MONTHLY_BUILDINGS")
    master_tbl, others = load_table("PROPERTY_FOLDERS"), load_table("OTHER_BUILDINGS")
    if monthly != master_tbl + others:
        print("   FAIL MONTHLY_BUILDINGS is not PROPERTY_FOLDERS then OTHER_BUILDINGS")
        failures.append("MONTHLY_BUILDINGS is not the master plus OTHER_BUILDINGS")
    master_words = {w.lower() for w in expected} | {x["name"].lower() for x in props}
    twice = sorted({f for f, ws in others
                    if f.lower() in master_words or any(w.lower() in master_words for w in ws)})
    if twice:
        print(f"   FAIL in both OTHER_BUILDINGS and properties.json: {twice}")
        failures.append("a building is in OTHER_BUILDINGS and the property master")
    else:
        print(f"   PASS {len(monthly)} buildings, {len(others)} of them outside the "
              f"master ({', '.join(f for f, _ in others)})")
    # The rule's patterns are broad enough to want a fence: these arrive in the
    # same mailbox, look similar, and are not monthly reports.
    not_monthly = [
        "2026-12-02 Lot -279 - 07.01.26 - 06.30.27 City & County of SF Property "
        "Tax Bill (1st Installment) (1).pdf",
        "2026-12-04 2026-2027 San-Francisco-Property-Tax Landing 4167-279.pdf",
        "2026-09-15 The Fitzgerald Weekly Report Client OneSheet.pdf",
        "2026-11-02 Ansel Comp Analysis.xlsx",
    ]
    claimed = [n for n in not_monthly if route(n, rules) == "Monthly Reports"]
    if claimed:
        print(f"   FAIL Monthly Reports claims what is not a monthly report: {claimed}")
        failures.append("Monthly Reports claims non-monthly files")
    else:
        print(f"   PASS {len(not_monthly)} look-alikes (tax bills, a weekly, a comp) "
              f"are not claimed")

    print(f"\n8. a new report type names its own folder ({len(NEW_TYPE_CASES)} case(s))")
    for filename, want in NEW_TYPE_CASES:
        got = report_type(filename, words)
        label = repr(want) if want else "_Unsorted (refuses to guess)"
        if got == want:
            print(f"   PASS {label:33} <- {filename[:46]}")
        else:
            print(f"   FAIL {filename!r}\n        wanted {want!r}, got {got!r}")
            failures.append(f"{filename!r} named {got!r}, wanted {want!r}")

    print("\n9. auto-naming never steals a file a rule owns")
    stolen = 0
    for filename, want in CASES:
        got = route(filename, rules)
        if got != want:
            print(f"   FAIL {filename!r} routes to {got!r}, not {want!r}")
            failures.append(f"auto-naming hijacked {filename!r}")
            stolen += 1
    if not stolen:
        print(f"   PASS all {len(CASES)} rule-owned files still reach their rule")

    print("\n10. a file the filer routes is a file the pipeline can claim")
    # The failure this catches is invisible from either side alone: the filer
    # puts a report in the right folder and reports success, the pipeline scans
    # that folder and reports success, and the report is never read because no
    # glob and no name_pattern matches it. That is exactly what happened to
    # "Landing 2026 Resi Budget.xlsx" on 2026-09-16 -- the filer's /budget/ rule
    # routed it correctly, while the entry only claimed *12_month_budget* and
    # *budget_accrual*. Only folders with an ACTIVE entry are checked: a pending
    # folder has no parser yet, so not claiming a file is its whole point.
    active = {}
    for e in cfg["subfolders"]:
        if e.get("status") == "active":
            active.setdefault(e["drive_folder"], []).append(e)
    unclaimable = 0
    for filename, want in CASES:
        entries = active.get(want)
        if not entries:
            continue
        low = filename.lower()
        if any(fnmatch.fnmatch(filename, e.get("file_glob") or "*")
               or any(fnmatch.fnmatch(low, p.lower())
                      for p in e.get("name_patterns") or [])
               for e in entries):
            continue
        print(f"   FAIL {filename!r} lands in {want!r}, which no active entry "
              f"can claim (glob or name_patterns)")
        failures.append(f"{filename!r} reaches {want!r} but is never read")
        unclaimable += 1
    if not unclaimable:
        print("   PASS every routed file matches an entry that reads its folder")

    print()
    if failures:
        print(f"FAIL: {len(failures)} problem(s)")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("PASS: the filing script and report_map.json agree, and every known "
          "report routes to a folder the pipeline reads.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
