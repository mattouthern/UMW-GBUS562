"""Load DHS APFS forecast downloads into SQLite, track changes, and search them.

Each Excel download becomes a dated snapshot. Records are matched across snapshots by
APFS Number, so loading a new download records which opportunities are new, which were
removed, and which fields changed.

Usage (from the top of the repository):
    .venv/bin/python capstone/forecast_db.py load            # load new downloads in dhs-forecast/
    .venv/bin/python capstone/forecast_db.py load FILE.xlsx  # load one specific file
    .venv/bin/python capstone/forecast_db.py status
    .venv/bin/python capstone/forecast_db.py changes

`load` with no file checks capstone/dhs-forecast/ for .xlsx downloads that haven't been
loaded yet (matched by file contents, so renaming a file doesn't reload it) and loads them
oldest first, by the latest "Forecast Published" date inside each file. A download older
than the latest one already loaded is skipped, so the change history stays in order.

The database is capstone/forecast.db and is committed to git so the history carries over
to new codespaces. No AI is used in this file.
"""

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
DB_PATH = HERE / "forecast.db"
DOWNLOADS = HERE / "dhs-forecast"

# Excel column -> database column. Every column in the download is kept.
COLUMNS = {
    "APFS Number": "apfs_number",
    "forecast_id": "forecast_id",
    "NAICS": "naics",
    "Component": "component",
    "Title": "title",
    "Contract Type": "contract_type",
    "Contract Vehicle": "contract_vehicle",
    "Dollar Range": "dollar_range",
    "Small Business Set-Aside": "set_aside",
    "Small Business Program": "sb_program",
    "Small Business Coordinator Email": "sb_coordinator_email",
    "Contract Status": "contract_status",
    "Contract Number": "contract_number",
    "Contractor": "incumbent",
    "Place of Performance City": "pop_city",
    "Place of Performance State": "pop_state",
    "Period of Performance Start": "pop_start",
    "Period of Performance End": "pop_end",
    "Primary Contact First Name": "contact_first",
    "Primary Contact Last Name": "contact_last",
    "Primary Contact Phone": "contact_phone",
    "Primary Contact Email": "contact_email",
    "Requirements Office": "requirements_office",
    "Description": "description",
    "Award Quarter": "award_quarter",
    "Award Date": "award_date",
    "Estimated Solicitation Release": "solicitation_date",
    "Forecast Published": "forecast_published",
    "Forecast Previously Published": "forecast_previously_published",
}
SOURCE_FIELDS = list(COLUMNS.values())

# Columns worked out from the source columns to make filtering possible.
DERIVED = ["naics_code", "naics_title", "agency", "office", "dollar_min", "dollar_max"]

# Changes to these fields are not reported (they change on every republish).
IGNORED_CHANGES = {"forecast_published", "forecast_previously_published", "forecast_id"}

CONTACT_FIELDS = ["contact_first", "contact_last", "contact_phone", "contact_email",
                  "sb_coordinator_email"]


class ForecastError(Exception):
    pass


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def connect(path=DB_PATH):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    cols = ",\n  ".join(f"{c} TEXT" for c in SOURCE_FIELDS if c != "apfs_number")
    conn.executescript(f"""
    CREATE TABLE IF NOT EXISTS snapshots (
      id INTEGER PRIMARY KEY,
      file_name TEXT, file_sha256 TEXT UNIQUE, loaded_at TEXT,
      latest_published TEXT, record_count INTEGER
    );
    CREATE TABLE IF NOT EXISTS records (
      snapshot_id INTEGER REFERENCES snapshots(id),
      apfs_number TEXT,
      {cols},
      naics_code TEXT, naics_title TEXT, agency TEXT, office TEXT,
      dollar_min REAL, dollar_max REAL,
      PRIMARY KEY (snapshot_id, apfs_number)
    );
    CREATE TABLE IF NOT EXISTS changes (
      snapshot_id INTEGER REFERENCES snapshots(id),
      apfs_number TEXT, change_type TEXT, field TEXT, old_value TEXT, new_value TEXT
    );
    """)
    return conn


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------

def _money(text):
    """'$2M' -> 2_000_000, '$350K' -> 350_000, '$3B' -> 3e9."""
    m = re.fullmatch(r"\$?\s*([\d.,]+)\s*([KMB]?)", text.strip(), re.IGNORECASE)
    if not m:
        return None
    value = float(m.group(1).replace(",", ""))
    return value * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()]


def parse_dollar_range(text):
    """'$2M - $4.9M' -> (2e6, 4.9e6). Handles 'Over $X' / 'Under $X'. Unknown -> (None, None)."""
    if not text:
        return None, None
    t = text.strip()
    parts = [p for p in re.split(r"\s*-\s*|\s+to\s+", t) if p]
    if len(parts) == 2:
        return _money(parts[0]), _money(parts[1])
    low = t.lower()
    if low.startswith(("over", "greater", "above", ">")):
        return _money(re.sub(r"^\D*", "$", t)), None
    if low.startswith(("under", "less", "below", "<")):
        return 0.0, _money(re.sub(r"^\D*", "$", t))
    return None, None


def _clean(value):
    if value is None or (isinstance(value, float) and pd.isna(value)) or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    return text or None


def read_download(xlsx_path):
    """Read one APFS Excel download. Returns a list of record dicts (cleaned)."""
    path = Path(xlsx_path)
    if not path.exists():
        raise ForecastError(f"File not found: {path}")
    df = pd.read_excel(path, sheet_name=0, dtype={"APFS Number": str, "NAICS": str})
    missing = [c for c in ("APFS Number", "Title", "Description") if c not in df.columns]
    if missing:
        raise ForecastError(f"{path.name} doesn't look like an APFS download; missing "
                            f"columns: {', '.join(missing)}")
    unknown = [c for c in df.columns if c not in COLUMNS]
    if unknown:
        print(f"Note: ignoring columns not seen before: {', '.join(unknown)}", file=sys.stderr)

    records = {}
    for row in df.to_dict(orient="records"):
        rec = {COLUMNS[k]: _clean(v) for k, v in row.items() if k in COLUMNS}
        if not rec.get("apfs_number"):
            continue
        naics = rec.get("naics") or ""
        code, _, title = naics.partition(" - ")
        rec["naics_code"] = code.strip() or None
        rec["naics_title"] = title.strip() or None
        comp = rec.get("component") or ""
        agency, _, office = comp.partition("/")
        rec["agency"] = agency.strip() or None
        rec["office"] = office.strip() or None
        rec["dollar_min"], rec["dollar_max"] = parse_dollar_range(rec.get("dollar_range"))
        records[rec["apfs_number"]] = rec  # a repeated number keeps the last row
    return list(records.values())


# ---------------------------------------------------------------------------
# Loading and change tracking
# ---------------------------------------------------------------------------

def latest_snapshot_id(conn):
    row = conn.execute("SELECT MAX(id) FROM snapshots").fetchone()
    return row[0]


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _latest_published(records):
    return max((r["forecast_published"] for r in records if r.get("forecast_published")),
               default=None)


def _already_loaded(conn, sha):
    return conn.execute("SELECT 1 FROM snapshots WHERE file_sha256 = ?", (sha,)).fetchone()


def load(xlsx_path, conn=None, records=None):
    """Load a download as a new snapshot and record changes since the previous one.
    Returns a summary dict. Loading the same file twice does nothing."""
    conn = conn or connect()
    path = Path(xlsx_path)
    if not path.exists():
        raise ForecastError(f"File not found: {path}")
    sha = _sha256(path)
    if _already_loaded(conn, sha):
        return {"loaded": False, "file": path.name, "reason": "already loaded"}

    records = records if records is not None else read_download(path)
    previous = latest_snapshot_id(conn)
    published = _latest_published(records)
    with conn:
        cur = conn.execute(
            "INSERT INTO snapshots (file_name, file_sha256, loaded_at, latest_published, "
            "record_count) VALUES (?, ?, ?, ?, ?)",
            (path.name, sha, datetime.now().isoformat(timespec="seconds"), published,
             len(records)))
        snap = cur.lastrowid
        fields = SOURCE_FIELDS + DERIVED
        conn.executemany(
            f"INSERT INTO records (snapshot_id, {', '.join(fields)}) "
            f"VALUES (?, {', '.join('?' for _ in fields)})",
            [[snap] + [r.get(f) for f in fields] for r in records])
        summary = {"loaded": True, "snapshot_id": snap, "file": path.name,
                   "records": len(records), "latest_forecast_published": published}
        if previous is None:
            summary["changes"] = "First snapshot: nothing to compare with yet."
            return summary
        diff = _diff(conn, previous, snap)
        conn.executemany(
            "INSERT INTO changes (snapshot_id, apfs_number, change_type, field, old_value, "
            "new_value) VALUES (?, ?, ?, ?, ?, ?)",
            [(snap, *d) for d in diff])
    counts = {}
    for d in diff:
        counts[d[1]] = counts.get(d[1], 0) + 1
    summary["changes"] = {"new": counts.get("new", 0), "removed": counts.get("removed", 0),
                          "field_changes": counts.get("changed", 0),
                          "records_changed": len({d[0] for d in diff if d[1] == "changed"})}
    return summary


def load_new_downloads(folder=DOWNLOADS, conn=None):
    """Load every .xlsx in folder that hasn't been loaded, oldest first. Returns a list of
    summaries, one per file (loaded or skipped, with the reason)."""
    conn = conn or connect()
    folder = Path(folder)
    if not folder.is_dir():
        raise ForecastError(f"Downloads folder not found: {folder}")
    files = [p for p in folder.glob("*.xlsx") if not p.name.startswith("~$")]  # skip Excel lock files

    results, pending = [], []
    for path in files:
        if _already_loaded(conn, _sha256(path)):
            continue
        try:
            records = read_download(path)
        except Exception as e:  # noqa: BLE001 - report the file and keep going
            results.append({"loaded": False, "file": path.name, "reason": f"could not read: {e}"})
            continue
        pending.append((_latest_published(records) or "", path.stat().st_mtime, path, records))

    row = conn.execute("SELECT latest_published FROM snapshots ORDER BY id DESC LIMIT 1").fetchone()
    newest_loaded = (row[0] if row else None) or ""
    for published, _, path, records in sorted(pending, key=lambda p: (p[0], p[1])):
        if published and newest_loaded and published < newest_loaded:
            results.append({"loaded": False, "file": path.name,
                            "reason": f"older than the latest loaded forecast (published "
                                      f"{published}, latest loaded {newest_loaded}). Load it "
                                      "by name if you really want it."})
            continue
        results.append(load(path, conn, records=records))
        newest_loaded = max(newest_loaded, published)
    if not files:
        results.append({"loaded": False, "reason": f"No .xlsx files in {folder}."})
    elif not results:
        results.append({"loaded": False, "reason": "No new downloads; every file is already loaded."})
    return results


def _rows(conn, snap):
    return {r["apfs_number"]: dict(r) for r in
            conn.execute("SELECT * FROM records WHERE snapshot_id = ?", (snap,))}


def _diff(conn, old_snap, new_snap):
    """List of (apfs_number, change_type, field, old, new)."""
    old, new = _rows(conn, old_snap), _rows(conn, new_snap)
    out = []
    for num in sorted(new.keys() - old.keys()):
        out.append((num, "new", None, None, new[num]["title"]))
    for num in sorted(old.keys() - new.keys()):
        out.append((num, "removed", None, old[num]["title"], None))
    for num in sorted(old.keys() & new.keys()):
        for f in SOURCE_FIELDS:
            if f in IGNORED_CHANGES:
                continue
            if (old[num].get(f) or None) != (new[num].get(f) or None):
                out.append((num, "changed", f, old[num].get(f), new[num].get(f)))
    return out


# ---------------------------------------------------------------------------
# Queries (used by the MCP server)
# ---------------------------------------------------------------------------

SUMMARY_FIELDS = ["apfs_number", "title", "agency", "office", "naics_code", "naics_title",
                  "dollar_range", "set_aside", "sb_program", "contract_status",
                  "contract_vehicle", "incumbent", "pop_state", "solicitation_date",
                  "award_date", "award_quarter"]


def _require_snapshot(conn):
    snap = latest_snapshot_id(conn)
    if snap is None:
        raise ForecastError("No forecast loaded yet. Run: forecast_db.py load <file.xlsx>")
    return snap


def status(conn=None):
    conn = conn or connect()
    snaps = [dict(r) for r in conn.execute(
        "SELECT id, file_name, loaded_at, latest_published, record_count FROM snapshots "
        "ORDER BY id")]
    return {"snapshots": snaps, "latest_snapshot_id": snaps[-1]["id"] if snaps else None}


def search(conn=None, keywords=None, naics_codes=None, naics_prefixes=None, agencies=None,
           sb_programs=None, include_unknown_sb=False, set_aside_only=False,
           contract_vehicles=None, states=None, min_dollars=None, max_dollars=None,
           solicitation_after=None, solicitation_before=None, award_after=None,
           award_before=None, contract_statuses=None, include_descriptions=False,
           limit=50):
    """Search the latest snapshot. Every filter is optional; filters are combined with AND,
    values inside one list filter with OR. Keywords match title or description (any word)."""
    conn = conn or connect()
    snap = _require_snapshot(conn)
    where, args = ["snapshot_id = ?"], [snap]

    def any_of(column, values, op="= ?", wrap=lambda v: v):
        values = [v for v in (values or []) if str(v).strip()]
        if values:
            where.append("(" + " OR ".join(f"{column} {op}" for _ in values) + ")")
            args.extend(wrap(str(v).strip()) for v in values)

    if keywords:
        kws = [k for k in keywords if k.strip()]
        if kws:
            where.append("(" + " OR ".join(
                "title LIKE ? OR description LIKE ?" for _ in kws) + ")")
            for k in kws:
                args += [f"%{k.strip()}%"] * 2
    any_of("naics_code", naics_codes)
    any_of("naics_code", naics_prefixes, "LIKE ?", lambda v: v + "%")
    any_of("UPPER(agency)", [a.upper() for a in agencies or []])
    any_of("UPPER(pop_state)", [s.upper() for s in states or []])
    any_of("contract_vehicle", contract_vehicles, "LIKE ?", lambda v: f"%{v}%")
    any_of("contract_status", contract_statuses, "LIKE ?", lambda v: f"%{v}%")
    if sb_programs:
        progs = [p.upper() for p in sb_programs]
        clause = "UPPER(sb_program) IN (" + ",".join("?" for _ in progs) + ")"
        if include_unknown_sb:
            clause = f"({clause} OR sb_program IS NULL OR UPPER(sb_program) = 'TBD')"
        where.append(clause)
        args += progs
    if set_aside_only:
        where.append("set_aside IN ('Full', 'Partial')")
    if min_dollars is not None:  # the range reaches at least this much
        where.append("(dollar_max IS NULL OR dollar_max >= ?)")
        args.append(float(min_dollars))
    if max_dollars is not None:  # the range starts at or below this
        where.append("(dollar_min IS NULL OR dollar_min <= ?)")
        args.append(float(max_dollars))
    for column, op, value in [("solicitation_date", ">=", solicitation_after),
                              ("solicitation_date", "<=", solicitation_before),
                              ("award_date", ">=", award_after),
                              ("award_date", "<=", award_before)]:
        if value:
            where.append(f"{column} IS NOT NULL AND {column} {op} ?")
            args.append(value)

    fields = SUMMARY_FIELDS + (["description"] if include_descriptions else [])
    sql = (f"SELECT {', '.join(fields)} FROM records WHERE {' AND '.join(where)} "
           "ORDER BY COALESCE(solicitation_date, award_date, '9999') , apfs_number")
    rows = [dict(r) for r in conn.execute(sql, args)]
    limit = max(1, min(int(limit or 50), 200))
    return {"snapshot_id": snap, "total_matches": len(rows), "returned": min(len(rows), limit),
            "opportunities": rows[:limit]}


def get(apfs_number, conn=None, include_contacts=False):
    conn = conn or connect()
    snap = _require_snapshot(conn)
    num = apfs_number.strip().upper()
    row = conn.execute("SELECT * FROM records WHERE snapshot_id = ? AND UPPER(apfs_number) = ?",
                       (snap, num)).fetchone()
    if row is None:
        old = conn.execute("SELECT snapshot_id, title FROM records WHERE UPPER(apfs_number) = ? "
                           "ORDER BY snapshot_id DESC LIMIT 1", (num,)).fetchone()
        if old:
            raise ForecastError(f"{num} ('{old['title']}') is not in the latest forecast; it "
                                f"was last seen in snapshot {old['snapshot_id']}.")
        raise ForecastError(f"No opportunity with APFS Number {num}.")
    rec = {k: row[k] for k in row.keys() if k != "snapshot_id"}
    if not include_contacts:
        for f in CONTACT_FIELDS:
            rec.pop(f, None)
        rec["contacts"] = "omitted; ask for them explicitly if needed"
    history = [dict(r) for r in conn.execute(
        "SELECT c.snapshot_id, s.loaded_at, c.change_type, c.field, c.old_value, c.new_value "
        "FROM changes c JOIN snapshots s ON s.id = c.snapshot_id "
        "WHERE UPPER(c.apfs_number) = ? ORDER BY c.snapshot_id", (num,))]
    rec["change_history"] = history
    return rec


def changes(conn=None, since_snapshot=None, change_types=None, fields=None, apfs_numbers=None,
            limit=100):
    """Changes recorded when later snapshots were loaded (default: the latest load only)."""
    conn = conn or connect()
    snap = _require_snapshot(conn)
    since = int(since_snapshot) if since_snapshot else snap
    where, args = ["c.snapshot_id >= ?"], [since]
    if change_types:
        where.append("c.change_type IN (" + ",".join("?" for _ in change_types) + ")")
        args += list(change_types)
    if fields:
        where.append("c.field IN (" + ",".join("?" for _ in fields) + ")")
        args += list(fields)
    if apfs_numbers:
        where.append("UPPER(c.apfs_number) IN (" + ",".join("?" for _ in apfs_numbers) + ")")
        args += [a.upper() for a in apfs_numbers]
    rows = [dict(r) for r in conn.execute(
        "SELECT c.snapshot_id, c.apfs_number, c.change_type, c.field, c.old_value, "
        "c.new_value, COALESCE(r.title, c.old_value) AS title FROM changes c "
        "LEFT JOIN records r ON r.snapshot_id = c.snapshot_id AND r.apfs_number = c.apfs_number "
        f"WHERE {' AND '.join(where)} ORDER BY c.snapshot_id, c.change_type, c.apfs_number",
        args)]
    n_snaps = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    note = None
    if n_snaps < 2:
        note = "Only one snapshot is loaded, so there is nothing to compare yet."
    limit = max(1, min(int(limit or 100), 500))
    return {"latest_snapshot_id": snap, "since_snapshot": since, "total_changes": len(rows),
            "returned": min(len(rows), limit), "note": note, "changes": rows[:limit]}


def overview(conn=None):
    """Counts by agency, small business program, NAICS sector, and dollar range."""
    conn = conn or connect()
    snap = _require_snapshot(conn)

    def counts(expr):
        return {(r[0] or "(blank)"): r[1] for r in conn.execute(
            f"SELECT {expr} AS k, COUNT(*) FROM records WHERE snapshot_id = ? "
            "GROUP BY k ORDER BY COUNT(*) DESC", (snap,))}
    return {"snapshot_id": snap,
            "records": conn.execute("SELECT COUNT(*) FROM records WHERE snapshot_id = ?",
                                    (snap,)).fetchone()[0],
            "by_agency": counts("agency"),
            "by_small_business_program": counts("sb_program"),
            "by_naics_2_digit": counts("SUBSTR(naics_code, 1, 2)"),
            "by_dollar_range": counts("dollar_range")}


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_load = sub.add_parser("load", help="load new downloads from dhs-forecast/ (or one file)")
    p_load.add_argument("xlsx", nargs="?", help="one file to load (default: every new "
                        "download in dhs-forecast/)")
    sub.add_parser("status", help="list loaded snapshots")
    p_changes = sub.add_parser("changes", help="show changes from the latest load")
    p_changes.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    try:
        if args.cmd == "load":
            result = load(args.xlsx) if args.xlsx else load_new_downloads()
            print(json.dumps(result, indent=2))
        elif args.cmd == "status":
            print(json.dumps(status(), indent=2))
        else:
            print(json.dumps(changes(limit=args.limit), indent=2))
    except ForecastError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
