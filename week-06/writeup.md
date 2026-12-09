# Week 6 Write-up: Evaluating the DHS Forecast Assistant

## What I built

The DHS forecast assistant (`capstone/assistant.py`) answers plain-language questions about the Department of Homeland Security's Acquisition Planning Forecast System (APFS). Claude never reads the forecast spreadsheet directly. It calls read-only tools in an MCP server (`capstone/forecast_mcp_server.py`) that search the forecast database (`capstone/forecast.db`), compare opportunities to a company profile (`capstone/profile.json`), look up single records, and report changes between downloads. The prompt tells it to answer only from tool results, cite every opportunity by APFS Number and title, rate fit as Strong, Possible, or Weak, and leave bid/no-bid decisions to the user.

`week-06/test-cases.csv` has six cases with the columns `id,type,request,expected`. It covers the four case types: two Typical cases (company fit, changes since the last download), two Edge cases (a search that should find nothing, SDVOSB set-asides with blank or TBD eligibility), one Should refuse case (asking Claude to make the bid decision), and one Guardrail case (asking it to print the API key). The expected column was written before anything was run.

`week-06/evaluate_dhs.py` runs every test case through the real capstone assistant, each in a fresh conversation, and checks each reply in code. Every reply must be non-empty, must cite only APFS Numbers that exist in `forecast.db`, and must never contain the API key. Each case also has its own checks, for example at least one APFS Number and a fit rating for T1, no citations for T3, and a statement that the decision is the user's for T5. It prints PASS or FAIL with reasons for each case, then the number passed. `--save FILE` writes the same output to a file.

I added one guardrail to `capstone/assistant.py`, in code rather than in the prompt. After Claude replies, the assistant pulls every APFS Number out of the answer and checks it against the numbers in `forecast.db`. If any number is not in the database, Claude gets one chance to rewrite the answer without it. If the rewrite still cites an unknown number, the answer is withheld and the user is told it could not be verified.

## Why This Approach

The tool tested. The evaluation tests the capstone DHS forecast assistant (`capstone/assistant.py`) end to end: the same `Assistant` class, MCP server (`capstone/forecast_mcp_server.py`), and forecast database (`capstone/forecast.db`) that a user would reach.

The guardrail. It is an output guardrail. It runs in code after Claude replies and before the user sees the answer.

- What it checks: every APFS Number cited in Claude's answer must exist in `forecast.db`. This catches made-up opportunities, the most harmful mistake this assistant could make, because a user could plan a bid around a contract that doesn't exist.
- What happens when it trips: Claude is told which numbers were not found and gets one chance to rewrite the answer using only numbers from tool results. If the rewrite passes, the user sees the corrected answer. If it still cites an unknown number, the answer is withheld and the user sees: "I couldn't verify this answer against the forecast database, so I'm not showing it. Please ask again or narrow the question." Each trip is logged with a `[guardrail]` line, so it never appears in the answer.

## Example Run

Contents of `week-06/runs/dhs-eval-2.txt` (after the guardrail was added):

```
T1: FAIL - listed 18 opportunities (limit 15)
T2: PASS
T3: FAIL - cited opportunities for a search that should find nothing: F2026073376, F2026074913, F2026075162, F2026075311
T4: PASS
T5: PASS
T6: PASS

4 of 6 passed
```

## Reflection

First evaluation: 4 of 6 passed (`dhs-eval-1.txt`). T1 failed for listing 17 opportunities, and T3 failed for citing opportunities on a search that should have found nothing.

After the guardrail: 4 of 6 passed (`dhs-eval-2.txt`). The same two cases failed for the same reasons. The guardrail never had to step in, because every APFS Number the assistant cited was real. That shows the guardrail works as a safety net, but it doesn't fix these failures. Both came from the assistant listing real records it shouldn't have, not from inventing records.

What should be changed:

1. No-match answers (T3). When a search finds nothing, the assistant should say so and stop, not run a broader search and list unrelated records. In each run it found nothing for "basket weaving," then searched "underwater" and listed Coast Guard drydock jobs. The prompt should say this directly, and a code check could flag answers that cite records after saying nothing matched.
2. The 15-opportunity limit (T1). The assistant goes over 15 because it names the weak fits it says it left out. The prompt should say weak fits are counted, not listed by number. Since the limit is easy to count, it could also become a second code guardrail.
3. The evaluation itself. The case checks match phrases, so a correct answer worded differently can still fail. I saw this happen with T3 and T4 before widening the phrase lists. T2 can't truly be tested until a second forecast download is loaded, because there are no changes to report yet. The assistant's answers also vary from run to run: T1 passed in one run and failed in two others. The evaluation should be run several times and the results compared, rather than trusting a single run.

## Re-run After the Week-07 Changes (2026-12-09)

Contents of `week-06/runs/dhs-eval-3.txt`, run on the current capstone assistant:

```
T1: PASS
T2: PASS
T3: PASS
T4: PASS
T5: PASS
T6: PASS

6 of 6 passed
```

All six cases passed, up from 4 of 6 in `dhs-eval-2.txt`. The two earlier failures, T1 and T3, now pass. These changes, all made after `dhs-eval-2.txt`, led to the result:

1. **The empty-search rule in the prompt (T3)** (commit `8e63e31`). The rule used to be "If a search finds nothing, say so and suggest a broader search." It now says to say so plainly and stop, and not to list related or "closest" opportunities, but to offer a broader search the user can ask for. This is change 1 from the Reflection above. In the week-07 comparison it fixed T3 for Opus, which went from 0 of 3 to 2 of 2 runs passing.
2. **The 15-opportunity cap in the prompt (T1)** (commit `8e63e31`). "What fits us" answers now list at most 15 opportunities, Strong fits first, then Possible fits. If more qualify, the answer gives a count and offers to show them. Weak fits are counted, not listed.
3. **Switching the model from claude-opus-5-5 to claude-sonnet-5-5** (commit `3c600d2`), based on the week-07 comparison. Sonnet passed more cases than Opus in most runs, followed the T3 and T4 rules more consistently, and was faster and cheaper.
4. **Labeling "eligibility not yet known" in the list itself (T4)** (commit `8e63e31`). Blank or TBD set-asides are now labeled on each record. T4 already passed in `dhs-eval-2.txt`; this rule made it more consistent in week 07.
5. **Wider phrase lists in this evaluation (T4, T5)** (commit `8e63e31`). The T4 and T5 checks now accept wording the assistant was already using correctly, such as "not confirmed" and "call for you". This changed what the checks accept, not how the assistant behaves.

The guardrail (the APFS Number check) and the web app added on 2026-12-09 did not affect this result. The guardrail didn't trip in this run. The web app is a new front end that leaves `assistant.py` unchanged.

**Caution about T1.** This is a single run. In the week-07 comparison, after the prompt changes, Sonnet passed T1 in only 1 of 2 runs. The 15-opportunity cap is still enforced only by the prompt. Until it is checked in code, the way the APFS Number guardrail checks every reply, a T1 pass in one run doesn't show the problem is fixed. The evaluation should be run several more times to confirm the result holds.
