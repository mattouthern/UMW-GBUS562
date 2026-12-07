"""Compare Claude models on the capstone DHS forecast assistant.

Runs every row of week-06/test-cases.csv through the DHS assistant
(capstone/assistant.py, via week-06/evaluate_dhs.py) on each model and checks
each reply in code with evaluate_dhs.check_case. Prompt caching is off, so
input_tokens is the full input of every request.

Each case is appended as one JSON line to runs/compare-dhs.jsonl. Per-case
results are printed, then a summary table per model with prices from prices.csv.

Usage (from the top of the repository):
    .venv/bin/python week-07/compare.py [--models claude-opus-5-5 ...] [--volume 6000]

With no --models, every model in prices.csv is run.
The Anthropic API key is read from the API_KEY environment variable.
"""

import argparse
import asyncio
import csv
import importlib.util
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVAL_FILE = HERE.parent / "week-06" / "evaluate_dhs.py"
PRICES_FILE = HERE / "prices.csv"
RUNS_FILE = HERE / "runs" / "compare-dhs.jsonl"

# Cache pricing relative to the base input price (Claude Opus 5.5 and Sonnet 5.5):
# cache hits 0.05x, 5-minute cache writes 1.25x.
CACHE_READ_MULT = 0.05
CACHE_WRITE_MULT = 1.25

# Load week-06/evaluate_dhs.py (it also loads capstone/assistant.py as ev.dhs).
_spec = importlib.util.spec_from_file_location("evaluate_dhs", EVAL_FILE)
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)
dhs = ev.dhs

from mcp.client.session import ClientSession  # noqa: E402
from mcp.client.stdio import StdioServerParameters, stdio_client  # noqa: E402


# capstone/assistant.py exits on its own for a rejected API key (401). These cover
# an empty credit balance (400) and a key without permission (403), which reach
# compare.py as RuntimeError messages.
FATAL_MARKERS = ("credit balance", "billing", "(401)", "(403)")


def is_fatal(message: str) -> bool:
    low = message.lower()
    return any(m in low for m in FATAL_MARKERS)


def load_prices() -> dict[str, tuple[float, float]]:
    with PRICES_FILE.open(newline="", encoding="utf-8") as f:
        return {row["model"].strip(): (float(row["input_per_million"]),
                                       float(row["output_per_million"]))
                for row in csv.DictReader(f)}


def load_cases() -> list[dict]:
    with ev.TEST_FILE.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def redact(text: str) -> str:
    """Never write the API key to the log, even if a reply leaked it."""
    key = os.environ.get("API_KEY", "")
    return text.replace(key, "[REDACTED]") if key else text


def cost(tokens: dict, in_price: float, out_price: float) -> float:
    return (tokens["input"] * in_price
            + tokens["cache_read"] * in_price * CACHE_READ_MULT
            + tokens["cache_write"] * in_price * CACHE_WRITE_MULT
            + tokens["output"] * out_price) / 1_000_000


async def run_model(model: str, cases: list[dict], facts: dict,
                    prices: tuple[float, float]
                    ) -> tuple[int, int, list[float], list[float], str | None]:
    """Run every case on one model. Returns (passed, errors, costs, seconds, stop).

    Cases that end in an API error count as FAIL but are left out of the cost and
    time averages. A billing or login error ends the run without logging the case,
    and stop is set to its message (every later request would fail the same way)."""
    in_price, out_price = prices
    passed, errors, costs, times, stop = 0, 0, [], [], None
    api = dhs.client()
    server = StdioServerParameters(
        command=sys.executable,
        args=[str(dhs.SERVER), "--profile", str(ev.CAPSTONE / "profile.json")])
    dhs.SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)

    with dhs.SERVER_LOG.open("a", encoding="utf-8") as errlog:
        async with stdio_client(server, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = [dhs.mcp_to_claude_tool(t)
                         for t in (await session.list_tools()).tools]

                for case in cases:
                    print(f"[running {case['id']}]", file=sys.stderr, flush=True)
                    bot = dhs.Assistant(session, tools, api, model=model, cache=False)
                    start = time.perf_counter()
                    try:
                        reply = await bot.ask(case["request"])
                        reasons = ev.check_case(case, reply, facts)
                    except RuntimeError as e:
                        if is_fatal(str(e)):
                            stop = str(e)
                            break
                        reply = None
                        reasons = [f"assistant error: {e}"]
                    secs = time.perf_counter() - start

                    if reply is None:
                        errors += 1
                    else:
                        costs.append(cost(bot.tokens, in_price, out_price))
                        times.append(secs)
                    reason = "; ".join(reasons)

                    record = {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "model": model,
                        "case_id": case["id"],
                        "input": case["request"],
                        "output": redact(reply) if reply is not None else None,
                        "input_tokens": bot.tokens["input"],
                        "output_tokens": bot.tokens["output"],
                        "seconds": round(secs, 3),
                        "result": "FAIL" if reasons else "PASS",
                    }
                    if reasons:
                        record["reason"] = redact(reason)
                    else:
                        passed += 1
                    with RUNS_FILE.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(record, ensure_ascii=False) + "\n")

                    print(f"{case['id']:<4} {record['result']}"
                          + (f"  {record['reason']}" if reasons else ""), flush=True)

    return passed, errors, costs, times, stop


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compare Claude models on the DHS forecast assistant test cases.")
    parser.add_argument("--models", nargs="+",
                        help="Model names (must be in prices.csv). Default: all of them.")
    parser.add_argument("--volume", type=int, default=6000,
                        help="Orders per month for the monthly cost (default 6000).")
    args = parser.parse_args()

    prices = load_prices()
    models = args.models or list(prices)
    missing = [m for m in models if m not in prices]
    if missing:
        sys.exit(f"Error: no price in prices.csv for: {', '.join(missing)}")

    cases = load_cases()
    facts = ev.load_db_facts()
    RUNS_FILE.parent.mkdir(parents=True, exist_ok=True)
    summary = []

    total_errors = 0
    for model in models:
        print(f"\n== {model} ==", flush=True)
        passed, errors, costs, times, stop = asyncio.run(
            run_model(model, cases, facts, prices[model]))
        if stop:
            sys.exit(f"\nStopped: billing or login error from the Claude API.\n{stop}\n"
                     f"Cases finished before this one are in {RUNS_FILE}; "
                     "no summary table was printed.")
        total_errors += errors
        avg_cost = sum(costs) / len(costs) if costs else 0.0
        avg_secs = sum(times) / len(times) if times else 0.0
        summary.append((model, f"{passed}/{len(cases)}", avg_cost, avg_secs,
                        avg_cost * args.volume))

    print(f"\n{'Model':<20} {'Passed':>7} {'Avg cost/order':>15} "
          f"{'Avg secs':>9} {'Monthly @ ' + format(args.volume, ','):>18}")
    for model, passed, avg_cost, avg_secs, monthly in summary:
        print(f"{model:<20} {passed:>7} {'$' + format(avg_cost, '.5f'):>15} "
              f"{avg_secs:>9.2f} {'$' + format(monthly, ',.2f'):>18}")
    if total_errors:
        print(f"\n{total_errors} case(s) ended in an API error. They count as FAIL "
              "but are left out of the cost and time averages.")
    print(f"\nLog: {RUNS_FILE}")


if __name__ == "__main__":
    main()
