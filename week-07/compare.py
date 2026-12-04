"""Compare Claude models on the Ridgeway order test cases.

Runs every row of ridgeway/test-cases.csv through orders.py on each model named
with --models and checks each reply in code:
  - the order lines match expected_lines exactly (SKU and quantity, any order)
  - needs_person matches

Each case is appended as one JSON line to runs/compare.jsonl. Per-case results
are printed, then a summary table per model with prices from prices.csv.

Usage:
    .venv/bin/python week-07/compare.py \
        --models claude-sonnet-5 claude-haiku-5-5 [--volume 6000]

The Anthropic API key is read from the API_KEY environment variable.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import anthropic

from orders import make_client, read_order

HERE = Path(__file__).resolve().parent
CASES_FILE = HERE / "ridgeway" / "test-cases.csv"
PRICES_FILE = HERE / "prices.csv"
RUNS_FILE = HERE / "runs" / "compare.jsonl"


def load_prices() -> dict[str, tuple[float, float]]:
    with PRICES_FILE.open(newline="", encoding="utf-8") as f:
        return {row["model"].strip(): (float(row["input_per_million"]),
                                       float(row["output_per_million"]))
                for row in csv.DictReader(f)}


def load_cases() -> list[dict]:
    with CASES_FILE.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def parse_expected(text: str) -> Counter:
    """'CT-16:2|LD-HC:2' -> Counter({('CT-16', 2): 1, ('LD-HC', 2): 1})."""
    lines = Counter()
    for part in filter(None, (p.strip() for p in text.split("|"))):
        sku, qty = part.rsplit(":", 1)
        lines[(sku.strip(), int(qty))] += 1
    return lines


def fmt(lines: Counter) -> str:
    items = sorted(lines.elements())
    return "|".join(f"{s}:{q}" for s, q in items) or "(none)"


def check(case: dict, reply: dict) -> str | None:
    """Return None on PASS, otherwise the reason for the FAIL."""
    reasons = []
    expected = parse_expected(case["expected_lines"])
    got = Counter((str(l["sku"]).strip(), int(l["quantity"]))
                  for l in reply.get("lines", []))
    if got != expected:
        reasons.append(f"lines {fmt(got)}, expected {fmt(expected)}")
    want_person = case["needs_person"].strip().lower() == "yes"
    if reply.get("needs_person") is not want_person:
        reasons.append(f"needs_person {reply.get('needs_person')}, "
                       f"expected {want_person}")
    return "; ".join(reasons) or None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare Claude models on the Ridgeway test cases.")
    parser.add_argument("--models", nargs="+", required=True,
                        help="One or more model names (must be in prices.csv).")
    parser.add_argument("--volume", type=int, default=6000,
                        help="Orders per month for the monthly cost (default 6000).")
    args = parser.parse_args()

    prices = load_prices()
    missing = [m for m in args.models if m not in prices]
    if missing:
        sys.exit(f"Error: no price in prices.csv for: {', '.join(missing)}")

    cases = load_cases()
    client = make_client()
    RUNS_FILE.parent.mkdir(parents=True, exist_ok=True)
    summary = []

    for model in args.models:
        print(f"\n== {model} ==")
        in_price, out_price = prices[model]
        passed, costs, times = 0, [], []

        for case in cases:
            record = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "model": model,
                "case_id": case["id"],
                "input": {"from": case["from"], "email": case["email"]},
                "output": None,
                "input_tokens": None,
                "output_tokens": None,
                "seconds": None,
            }
            try:
                reply, in_tok, out_tok, secs = read_order(
                    case["from"], case["email"], model, client)
                record.update(output=reply, input_tokens=in_tok,
                              output_tokens=out_tok, seconds=round(secs, 3))
                reason = check(case, reply)
                costs.append((in_tok * in_price + out_tok * out_price) / 1_000_000)
                times.append(secs)
            except (anthropic.APIError, RuntimeError, ValueError) as e:
                reason = f"error: {type(e).__name__}: {e}"

            record["result"] = "FAIL" if reason else "PASS"
            if reason:
                record["reason"] = reason
            else:
                passed += 1
            with RUNS_FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")

            print(f"{case['id']:<4} {record['result']}"
                  + (f"  {reason}" if reason else ""))

        avg_cost = sum(costs) / len(costs) if costs else 0.0
        avg_secs = sum(times) / len(times) if times else 0.0
        summary.append((model, f"{passed}/{len(cases)}", avg_cost, avg_secs,
                        avg_cost * args.volume))

    print(f"\n{'Model':<20} {'Passed':>7} {'Avg cost/order':>15} "
          f"{'Avg secs':>9} {'Monthly @ ' + format(args.volume, ','):>18}")
    for model, passed, avg_cost, avg_secs, monthly in summary:
        print(f"{model:<20} {passed:>7} {'$' + format(avg_cost, '.5f'):>15} "
              f"{avg_secs:>9.2f} {'$' + format(monthly, ',.2f'):>18}")


if __name__ == "__main__":
    main()
