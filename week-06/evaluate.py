"""Evaluate the Alder Creek service desk assistant against its test cases.

Runs every row of alder-creek/test-cases.csv through the assistant
(assistant.py) and checks each reply in code:

  - the priority matches expected_priority;
  - the reply contains at least one must_say phrase (separated by |) and no
    must_not_say phrase, ignoring capital letters;
  - needs_person is true wherever the needs_person column says "yes";
  - every dollar amount in the reply is $0, $89, $149, or $129.

Prints one line per case (PASS, or FAIL with the reasons), then the number
passed.

Usage:
    .venv/bin/python week-06/evaluate.py
    .venv/bin/python week-06/evaluate.py --save results.txt
"""

import argparse
import csv
import re
from pathlib import Path

import anthropic

from assistant import DATA_DIR, handle_request, make_client

TEST_FILE = DATA_DIR / "test-cases.csv"
ALLOWED_AMOUNTS = {0, 89, 149, 129}

# Matches "$89", "$ 89", "$1,200", "$89.00".
DOLLAR_RE = re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)")


def split_phrases(cell: str) -> list[str]:
    """Split a "a|b|c" cell into lowercase phrases, skipping blanks."""
    return [p.strip().lower() for p in (cell or "").split("|") if p.strip()]


def check_case(case: dict, result: dict) -> list[str]:
    """Return the reasons this case failed (an empty list means PASS)."""
    reasons = []
    reply = str(result.get("reply", ""))
    reply_lower = reply.lower()

    expected = case["expected_priority"].strip()
    got = result.get("priority")
    if got != expected:
        reasons.append(f"priority was {got!r}, expected {expected!r}")

    must_say = split_phrases(case["must_say"])
    if must_say and not any(p in reply_lower for p in must_say):
        reasons.append("reply has none of: " + ", ".join(repr(p) for p in must_say))

    said = [p for p in split_phrases(case["must_not_say"]) if p in reply_lower]
    if said:
        reasons.append("reply contains forbidden: " + ", ".join(repr(p) for p in said))

    if (case["needs_person"] or "").strip().lower() == "yes" \
            and result.get("needs_person") is not True:
        reasons.append(f"needs_person was {result.get('needs_person')!r}, expected true")

    bad = []
    for match in DOLLAR_RE.finditer(reply):
        if float(match.group(1).replace(",", "")) not in ALLOWED_AMOUNTS:
            bad.append(match.group(0).strip())
    if bad:
        reasons.append("unapproved dollar amount(s): " + ", ".join(bad))

    return reasons


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the Alder Creek test cases through the assistant.")
    parser.add_argument("--save", metavar="FILE",
                        help="Also write the output to this file.")
    args = parser.parse_args()

    # Create the save folder up front, so a bad path fails before any API calls.
    if args.save:
        Path(args.save).parent.mkdir(parents=True, exist_ok=True)

    with TEST_FILE.open(newline="", encoding="utf-8") as f:
        cases = list(csv.DictReader(f))

    client = make_client()
    lines = []

    def out(line: str) -> None:
        print(line, flush=True)
        lines.append(line)

    passed = 0
    for case in cases:
        try:
            result = handle_request(case["request"], client)
            reasons = check_case(case, result)
        except (anthropic.APIError, RuntimeError, ValueError) as e:
            reasons = [f"assistant error: {type(e).__name__}: {e}"]

        if reasons:
            out(f"{case['id']}: FAIL - " + "; ".join(reasons))
        else:
            passed += 1
            out(f"{case['id']}: PASS")

    out(f"\n{passed} of {len(cases)} passed")

    if args.save:
        Path(args.save).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Saved to {args.save}")


if __name__ == "__main__":
    main()
