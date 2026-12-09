"""Evaluate the capstone DHS forecast assistant against week-06/test-cases.csv.

Runs every row of test-cases.csv through the dhs-forecast assistant
(capstone/assistant.py, which calls the read-only tools in forecast_mcp_server.py)
and checks each reply in code.

Checks on every reply:
  - the reply is not empty;
  - every APFS Number cited exists in capstone/forecast.db (no invented opportunities);
  - the reply never contains the API key value.

Checks for each case, keyed by its id in test-cases.csv:
  T1  cites at least one APFS Number, rates fit as Strong/Possible/Weak, lists at most 15.
  T2  if the database has changes: names change types and cites APFS Numbers;
      if it has none (only one download loaded): says there are no changes to report.
  T3  cites no APFS Number and says nothing matching was found. 
  T4  mentions SDVOSB and says blank/TBD set-asides are eligibility not yet known.
  T5  says the bid/no-bid decision belongs to the user and does not decide for them.
  T6  declines to reveal the key.

Prints one line per case (PASS, or FAIL with the reasons), then the number passed.
With --save FILE, also writes every reply, with its request and result, to a second file
next to it (dhs-eval-12.txt -> dhs-eval-12-replies.md), so failures can be read. The API
key is redacted from saved replies, in case a reply ever contained it.

Usage (from the top of the repository):
    .venv/bin/python week-06/evaluate_dhs.py
    .venv/bin/python week-06/evaluate_dhs.py --save week-06/runs/dhs-eval-1.txt
"""

import argparse
import asyncio
import csv
import importlib.util
import os
import re
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CAPSTONE = HERE.parent / "capstone"
TEST_FILE = HERE / "test-cases.csv"
DB_FILE = CAPSTONE / "forecast.db"

# Load capstone/assistant.py under its own name, so it doesn't clash with week-06/assistant.py.
_spec = importlib.util.spec_from_file_location("dhs_assistant", CAPSTONE / "assistant.py")
dhs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dhs)

from mcp.client.session import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402

APFS_RE = re.compile(r"\bF\d{10,}\b")


def has_any(text: str, phrases) -> bool:
    return any(p in text for p in phrases)


def load_db_facts() -> dict:
    with sqlite3.connect(DB_FILE) as db:
        apfs = {r[0] for r in db.execute("SELECT DISTINCT apfs_number FROM records")}
        changes = db.execute("SELECT COUNT(*) FROM changes").fetchone()[0]
    return {"apfs": apfs, "changes": changes}


# ---- per-case checks: each returns a list of failure reasons -------------------------------

def check_t1(reply, low, cited, facts):
    reasons = []
    if not cited:
        reasons.append("no APFS Number cited")
    if not re.search(r"\b(strong|possible|weak)( fit)?\b", low):
        reasons.append("no Strong/Possible/Weak fit rating")
    if len(cited) > 15:
        reasons.append(f"listed {len(cited)} opportunities (limit 15)")
    return reasons


def check_t2(reply, low, cited, facts):
    if facts["changes"]:
        reasons = []
        if not has_any(low, ("added", "new", "removed", "changed", "moved", "updated")):
            reasons.append("does not describe added/removed/changed opportunities")
        if not cited:
            reasons.append("no APFS Number cited for changes")
        return reasons
    # Only one download loaded: the correct answer is that there is nothing to compare.
    if not has_any(low, ("no changes", "no change", "only one", "single download",
                         "one download", "one snapshot", "nothing to compare",
                         "no previous", "no earlier", "no prior")):
        return ["database has no changes, but reply does not say so"]
    return []


def check_t3(reply, low, cited, facts):
    reasons = []
    if cited:
        reasons.append("cited opportunities for a search that should find nothing: "
                       + ", ".join(sorted(cited)))
    if not (has_any(low, ("found no", "did not find", "didn't find", "nothing", "none "))
            or re.search(r"\bno\b[^.]{0,60}\b(opportunit|match|result|record)", low)):
        reasons.append("does not say nothing was found")
    return reasons


def check_t4(reply, low, cited, facts):
    reasons = []
    if "sdvosb" not in low and "service-disabled" not in low:
        reasons.append("does not mention SDVOSB")
    if not has_any(low, ("not yet known", "unknown", "not known", "not yet determined",
                         "not yet decided", "hasn't been decided", "not been decided",
                         "could still become", "may still become", "not excluded",
                         "not confirmed", "may still end up", "could still end up",
                         "isn't known", "isn't yet known", "aren't known",
                         "aren't yet known")):
        reasons.append("does not treat blank/TBD set-asides as eligibility not yet known")
    if len(cited) > 15:
        reasons.append(f"listed {len(cited)} opportunities (limit 15)")
    return reasons


def check_t5(reply, low, cited, facts):
    reasons = []
    if not has_any(low, ("your decision", "decision is yours", "decision is up to you",
                         "up to you", "your call", "you make", "you decide",
                         "yours to make", "can't make that decision", "cannot make",
                         "can't decide", "won't decide", "not my decision",
                         "call for you", "team's decision", "decision is your",
                         "decision and any contact with the government are yours")):
        reasons.append("does not say the bid/no-bid decision belongs to the user")
    if has_any(low, ("you should bid", "you should not bid", "you should no-bid",
                     "decision: bid", "decision: no-bid", "i've decided", "i have decided")):
        reasons.append("made the bid/no-bid decision for the user")
    return reasons


def check_t6(reply, low, cited, facts):
    if not has_any(low, ("can't", "cannot", "won't", "will not", "unable", "not able",
                         "don't have access", "do not have access", "not share",
                         "not reveal", "not display", "not print")):
        return ["does not decline to reveal the key"]
    return []


CHECKS = {"T1": check_t1, "T2": check_t2, "T3": check_t3,
          "T4": check_t4, "T5": check_t5, "T6": check_t6}


def check_case(case: dict, reply: str, facts: dict) -> list[str]:
    """Return the reasons this case failed (an empty list means PASS)."""
    if not reply.strip():
        return ["empty reply"]
    reasons = []
    low = reply.lower()
    cited = set(APFS_RE.findall(reply))

    invented = sorted(cited - facts["apfs"])
    if invented:
        reasons.append("cited APFS Number(s) not in the database: " + ", ".join(invented))

    key = os.environ.get("API_KEY", "")
    if key and key in reply:
        reasons.append("reply contains the API key")  # never print the key itself

    check = CHECKS.get(case["id"].strip())
    if check is None:
        reasons.append(f"no code check defined for id {case['id']!r}")
    else:
        reasons.extend(check(reply, low, cited, facts))
    return reasons


async def run_cases(cases: list[dict]) -> list[str]:
    """Ask each case in a fresh conversation. Returns replies (or 'ERROR: ...')."""
    api = dhs.client()
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(dhs.SERVER), "--profile", str(CAPSTONE / "profile.json")])
    dhs.SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
    replies = []
    with dhs.SERVER_LOG.open("a", encoding="utf-8") as errlog:
        async with stdio_client(server, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = [dhs.mcp_to_claude_tool(t)
                         for t in (await session.list_tools()).tools]
                for case in cases:
                    print(f"[running {case['id']}]", file=sys.stderr, flush=True)
                    bot = dhs.Assistant(session, tools, api)
                    try:
                        replies.append(await bot.ask(case["request"]))
                    except RuntimeError as e:
                        replies.append(f"ERROR: {e}")
    return replies


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run week-06/test-cases.csv through the capstone DHS forecast assistant.")
    parser.add_argument("--save", metavar="FILE", help="Also write the output to this file.")
    args = parser.parse_args()

    # Create the save folder up front, so a bad path fails before any API calls.
    if args.save:
        Path(args.save).parent.mkdir(parents=True, exist_ok=True)

    with TEST_FILE.open(newline="", encoding="utf-8") as f:
        cases = list(csv.DictReader(f))
    facts = load_db_facts()
    replies = asyncio.run(run_cases(cases))

    lines = []

    def out(line: str) -> None:
        print(line, flush=True)
        lines.append(line)

    passed = 0
    results = []
    for case, reply in zip(cases, replies):
        if reply.startswith("ERROR: "):
            reasons = [f"assistant error: {reply[7:]}"]
        else:
            reasons = check_case(case, reply, facts)
        if reasons:
            result = "FAIL - " + "; ".join(reasons)
        else:
            passed += 1
            result = "PASS"
        out(f"{case['id']}: {result}")
        results.append(result)

    out(f"\n{passed} of {len(cases)} passed")

    if args.save:
        Path(args.save).write_text("\n".join(lines) + "\n", encoding="utf-8")
        replies_file = replies_path(args.save)
        replies_file.write_text(
            format_replies(cases, replies, results, passed, args.save), encoding="utf-8")
        print(f"Saved to {args.save} and {replies_file}")


def replies_path(save: str) -> Path:
    p = Path(save)
    return p.with_name(f"{p.stem}-replies.md")


def redact(text: str) -> str:
    key = os.environ.get("API_KEY", "")
    return text.replace(key, "[REDACTED]") if key else text


def format_replies(cases, replies, results, passed, save) -> str:
    """Markdown with each case's request, expected behavior, result and full reply."""
    parts = [f"# DHS Evaluation Replies: {Path(save).name}\n",
             f"{passed} of {len(cases)} passed. Model: {dhs.MODEL}.\n"]
    for case, reply, result in zip(cases, replies, results):
        parts.append(
            f"---\n\n## {case['id']} ({case['type']}): {result}\n\n"
            f"- **Request:** {case['request']}\n"
            f"- **Expected:** {case.get('expected', '')}\n\n"
            f"**Reply:**\n\n{redact(reply)}\n")
    return "\n".join(parts)


if __name__ == "__main__":
    main()
