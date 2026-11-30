"""MCP server for the DHS APFS forecast database (read-only tools).

Tools:
  get_forecast_overview()      what is loaded: snapshots, counts by agency, program, sector, size
  get_company_profile()        the company capability profile the user is matching against
  search_opportunities(...)    filter the latest forecast (NAICS, agency, set-aside, dollars,
                               dates, vehicle, state, keywords)
  shortlist_for_profile(...)   apply the profile's hard filters and return descriptions so the
                               assistant can rate fit
  get_opportunity(apfs)        one full record and its change history
  list_changes(...)            new / removed / changed records from the latest load (or since
                               an earlier snapshot)

Usage (from the top of the repository):
    .venv/bin/python capstone/forecast_mcp_server.py
    .venv/bin/python capstone/forecast_mcp_server.py --profile path/to/profile.json

Load forecasts first with forecast_db.py. The server talks MCP over stdio, so all logging goes
to stderr. It also works from Claude Desktop or Claude Code as a stdio MCP server.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forecast_db as db  # noqa: E402

HERE = Path(__file__).resolve().parent
DEFAULT_PROFILE = HERE / "profile.json"


def log(*args):
    print("[forecast_mcp_server]", *args, file=sys.stderr, flush=True)


def load_profile(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ToolError(f"Profile file not found: {path}")
    except json.JSONDecodeError as e:
        raise ToolError(f"Profile file {path} is not valid JSON: {e}")


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except db.ForecastError as e:
        raise ToolError(str(e))


StrList = Annotated[list[str] | None, Field(default=None)]
Date = Annotated[str | None, Field(default=None, description="YYYY-MM-DD")]


def create_server(profile_path):
    mcp = MCPServer("dhs-forecast")
    read_only = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)

    def get_forecast_overview() -> dict:
        return {**_run(db.status), **_run(db.overview)}

    def get_company_profile() -> dict:
        return load_profile(profile_path)

    def search_opportunities(
        keywords: Annotated[list[str] | None, Field(
            default=None, description="Words or phrases; matches title OR description "
            "(any of them). Case-insensitive substring match, so 'cyber' finds 'cybersecurity'."
        )] = None,
        naics_codes: Annotated[list[str] | None, Field(
            default=None, description="Exact 6-digit NAICS codes, e.g. ['541512']")] = None,
        naics_prefixes: Annotated[list[str] | None, Field(
            default=None, description="NAICS prefixes, e.g. ['5415'] for computer services, "
            "['23'] for construction")] = None,
        agencies: Annotated[list[str] | None, Field(
            default=None, description="DHS components: USCG, DHS HQ, USCIS, TSA, FEMA, CBP, "
            "ICE, USSS, FLETC, CISA, ...")] = None,
        sb_programs: Annotated[list[str] | None, Field(
            default=None, description="Small Business Program values: SB, 8(a), HUBZone, "
            "SDVOSB, WOSB, AbilityOne")] = None,
        include_unknown_sb: Annotated[bool, Field(
            description="With sb_programs, also return records whose program is blank or TBD "
            "(they may still be set aside later)")] = False,
        set_aside_only: Annotated[bool, Field(
            description="Only records marked as a Full or Partial small business set-aside")
        ] = False,
        contract_vehicles: Annotated[list[str] | None, Field(
            default=None, description="Substring match on contract vehicle, e.g. 'OASIS', "
            "'SEWP', 'GSA Schedule', 'STARS'")] = None,
        states: Annotated[list[str] | None, Field(
            default=None, description="Place of performance state codes, e.g. ['VA','DC']")
        ] = None,
        min_dollars: Annotated[float | None, Field(
            default=None, description="Keep records whose dollar range reaches at least this "
            "amount (dollars, e.g. 5000000)")] = None,
        max_dollars: Annotated[float | None, Field(
            default=None, description="Keep records whose dollar range starts at or below "
            "this amount")] = None,
        solicitation_after: Date = None,
        solicitation_before: Date = None,
        award_after: Date = None,
        award_before: Date = None,
        contract_statuses: Annotated[list[str] | None, Field(
            default=None, description="Substring match on Contract Status, e.g. "
            "'New Requirement', 'Follow On', 'Recompete', 'Non-Competitive'")] = None,
        include_descriptions: Annotated[bool, Field(
            description="Include the full description text (longer results)")] = False,
        limit: Annotated[int, Field(description="Max records to return (1-200)")] = 50,
    ) -> dict:
        return _run(db.search, keywords=keywords, naics_codes=naics_codes,
                    naics_prefixes=naics_prefixes, agencies=agencies, sb_programs=sb_programs,
                    include_unknown_sb=include_unknown_sb, set_aside_only=set_aside_only,
                    contract_vehicles=contract_vehicles, states=states,
                    min_dollars=min_dollars, max_dollars=max_dollars,
                    solicitation_after=solicitation_after,
                    solicitation_before=solicitation_before, award_after=award_after,
                    award_before=award_before, contract_statuses=contract_statuses,
                    include_descriptions=include_descriptions, limit=limit)

    def shortlist_for_profile(
        match_on: Annotated[Literal["naics", "keywords", "naics_or_keywords"], Field(
            description="How to find candidates: the profile's NAICS codes, its capability "
            "keywords (catches work listed under other NAICS codes), or either")
        ] = "naics_or_keywords",
        eligible_only: Annotated[bool, Field(
            description="Drop records reserved for a small business program the company "
            "doesn't hold. Records with a blank/TBD program are kept.")] = True,
        within_dollar_range: Annotated[bool, Field(
            description="Apply the profile's dollar range")] = True,
        only_new_since_last_load: Annotated[bool, Field(
            description="Only records that were new in the latest load")] = False,
        limit: Annotated[int, Field(description="Max records to return (1-200)")] = 150,
    ) -> dict:
        p = load_profile(profile_path)
        rng = p.get("dollar_range") or {}
        common = dict(min_dollars=rng.get("min") if within_dollar_range else None,
                      max_dollars=rng.get("max") if within_dollar_range else None,
                      include_descriptions=True, limit=200)
        found = {}
        if match_on in ("naics", "naics_or_keywords") and p.get("naics_codes"):
            for r in _run(db.search, naics_codes=p["naics_codes"], **common)["opportunities"]:
                found.setdefault(r["apfs_number"], {**r, "matched_on": []})["matched_on"].append("naics")
        if match_on in ("keywords", "naics_or_keywords") and p.get("capability_keywords"):
            for r in _run(db.search, keywords=p["capability_keywords"], **common)["opportunities"]:
                found.setdefault(r["apfs_number"], {**r, "matched_on": []})["matched_on"].append("keywords")

        # Programs the company can bid on. An 'SB' set-aside is open to any small business,
        # so holding any program (the company is small) counts as holding SB. A company with
        # no programs (not small) can only bid on records with no program or TBD.
        held = {s.upper() for s in p.get("small_business_programs", [])}
        if held:
            held.add("SB")
        dropped_ineligible = 0
        rows = []
        for r in found.values():
            prog = (r.get("sb_program") or "").upper()
            if eligible_only and prog and prog != "TBD" and prog not in held:
                dropped_ineligible += 1
                continue
            rows.append(r)

        if only_new_since_last_load:
            new = {c["apfs_number"] for c in
                   _run(db.changes, change_types=["new"], limit=500)["changes"]}
            rows = [r for r in rows if r["apfs_number"] in new]

        rows.sort(key=lambda r: (r.get("solicitation_date") or r.get("award_date") or "9999"))
        limit = max(1, min(int(limit or 150), 200))
        return {
            "profile": p.get("company"),
            "candidates": len(rows),
            "returned": min(len(rows), limit),
            "dropped_as_ineligible": dropped_ineligible,
            "note": ("These passed the hard filters only. Read each description and rate fit "
                     "against the profile before recommending anything."),
            "opportunities": rows[:limit],
        }

    def get_opportunity(
        apfs_number: Annotated[str, Field(description="APFS Number, e.g. F2025069423")],
        include_contacts: Annotated[bool, Field(
            description="Include the government point-of-contact names, phones and emails. "
            "Only when the user asks for contacts.")] = False,
    ) -> dict:
        return _run(db.get, apfs_number, include_contacts=include_contacts)

    def list_changes(
        since_snapshot: Annotated[int | None, Field(
            default=None, description="Include changes from this snapshot id onward "
            "(default: only the latest load). See get_forecast_overview for ids.")] = None,
        change_types: Annotated[list[Literal["new", "removed", "changed"]] | None, Field(
            default=None)] = None,
        fields: Annotated[list[str] | None, Field(
            default=None, description="Only changes to these fields, e.g. award_date, "
            "solicitation_date, dollar_range, sb_program, set_aside, contract_status")] = None,
        apfs_numbers: StrList = None,
        limit: Annotated[int, Field(description="Max changes to return (1-500)")] = 100,
    ) -> dict:
        return _run(db.changes, since_snapshot=since_snapshot, change_types=change_types,
                    fields=fields, apfs_numbers=apfs_numbers, limit=limit)

    mcp.add_tool(get_forecast_overview, annotations=read_only, description=(
        "Show what forecast data is loaded (snapshot ids, file names, load dates, the latest "
        "'Forecast Published' date) and counts of the latest snapshot by agency, small "
        "business program, 2-digit NAICS sector, and dollar range. Call this first if you "
        "need the valid agency or program values."))
    mcp.add_tool(get_company_profile, annotations=read_only, description=(
        "Get the user's company capability profile: NAICS codes, small business "
        "certifications, contract vehicles held, preferred agencies and states, dollar range, "
        "capability keywords, past performance, and work that is not a fit."))
    mcp.add_tool(search_opportunities, annotations=read_only, description=(
        "Search the latest DHS forecast snapshot. All filters are optional and combined with "
        "AND; values inside one list are OR. Returns total_matches and up to `limit` records "
        "(APFS Number, title, agency, office, NAICS, dollar range, set-aside, small business "
        "program, status, vehicle, incumbent, state, estimated solicitation date, award date). "
        "Dollar values are ranges; filters compare against the range. Blank or TBD fields are "
        "common - say so when they affect an answer."))
    mcp.add_tool(shortlist_for_profile, annotations=read_only, description=(
        "Find candidate opportunities for the company profile: match on the profile's NAICS "
        "codes and/or capability keywords, drop records reserved for programs the company "
        "doesn't hold, and apply its dollar range. Returns descriptions so you can rate each "
        "candidate's fit (strong / possible / weak) with a one-line reason."))
    mcp.add_tool(get_opportunity, annotations=read_only, description=(
        "Get every field of one opportunity in the latest snapshot, plus its change history "
        "across loaded snapshots. Contacts are omitted unless include_contacts is true."))
    mcp.add_tool(list_changes, annotations=read_only, description=(
        "List what changed between forecast downloads: 'new' records, 'removed' records "
        "(no longer in the forecast - possibly awarded or cancelled), and 'changed' fields "
        "with old and new values. Defaults to the latest load only."))
    return mcp


def main():
    parser = argparse.ArgumentParser(description="DHS forecast MCP server (stdio).")
    parser.add_argument("--profile", default=str(DEFAULT_PROFILE),
                        help="company profile JSON (default: profile.json next to this file)")
    args = parser.parse_args()
    try:
        info = db.status()
    except Exception as e:  # noqa: BLE001
        sys.exit(f"Could not open the forecast database: {e}")
    if not info["snapshots"]:
        log("Warning: no forecast loaded yet. Run forecast_db.py load <file.xlsx>.")
    else:
        last = info["snapshots"][-1]
        log(f"{len(info['snapshots'])} snapshot(s); latest: {last['file_name']} "
            f"({last['record_count']} records)")
    log(f"Profile: {args.profile}")
    create_server(args.profile).run("stdio")


if __name__ == "__main__":
    main()
