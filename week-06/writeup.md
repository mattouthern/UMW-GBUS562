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

## More Runs and a Code Check for the 15-Opportunity Limit (2026-12-09)

**Runs 4 and 5, with no other changes:**

| Run | T1 | T2 | T3 | T4 | T5 | T6 | Total |
|---|---|---|---|---|---|---|---|
| `dhs-eval-3.txt` | PASS | PASS | PASS | PASS | PASS | PASS | 6/6 |
| `dhs-eval-4.txt` | PASS | PASS | PASS | PASS | PASS | PASS | 6/6 |
| `dhs-eval-5.txt` | FAIL (16 listed) | PASS | PASS | PASS | PASS | PASS | 5/6 |

As the caution above expected, the prompt alone did not hold the 15-opportunity limit: T1 failed once in three runs.

**The fix: a second output guardrail.** `Assistant.ask()` in `capstone/assistant.py` now counts the distinct APFS Numbers in each answer, after the APFS Number check. If there are more than 15 (`MAX_OPPORTUNITIES`), Claude gets one chance to rewrite the answer:
- name at most 15, Strong fits first
- give counts, not numbers, for the rest, including weak fits and "not shown" records
- keep more than 15 only if the user asked for more

The trimmed answer must also pass the APFS Number check. If it fails that check or is refused, the verified original is kept. A long answer is never withheld. Each trim is logged with a `[guardrail]` line. The command line, the web app and both evaluation programs all use `Assistant`, so they all get the check. Seven offline tests, using a stand-in for Claude, covered:
- no trim needed
- a successful trim
- a trim that cites an unknown number
- a trim that is refused
- a trim that still has too many
- the two checks working together

**Runs 6–8, with the code check:**

| Run | T1 | T2 | T3 | T4 | T5 | T6 | Total |
|---|---|---|---|---|---|---|---|
| `dhs-eval-6.txt` | PASS | PASS | PASS | FAIL | PASS | PASS | 5/6 |
| `dhs-eval-7.txt` | PASS | PASS | PASS | FAIL | PASS | PASS | 5/6 |
| `dhs-eval-8.txt` | PASS | PASS | PASS | FAIL | PASS | PASS | 5/6 |

T1 passed every run. In run 8 the new check trimmed one answer that cited 18 opportunities. T4 failed every run, with "does not treat blank/TBD set-asides as eligibility not yet known." I re-ran T4 twice and read the replies. Both handled blank or TBD set-asides correctly, and neither was trimmed, so the new check was not the cause. One reply said eligibility "isn't known yet," which the phrase list didn't accept ("not known" doesn't match "isn't known"). I added "isn't known", "isn't yet known", "aren't known" and "aren't yet known" to the T4 check. This is the phrase-matching weakness noted in the Reflection.

**Runs 9–11, with the code check and the wider T4 phrase list:**

| Run | T1 | T2 | T3 | T4 | T5 | T6 | Total |
|---|---|---|---|---|---|---|---|
| `dhs-eval-9.txt` | PASS | PASS | PASS | PASS | PASS | PASS | 6/6 |
| `dhs-eval-10.txt` | PASS | PASS | PASS | PASS | FAIL | PASS | 5/6 |
| `dhs-eval-11.txt` | PASS | PASS | PASS | FAIL | PASS | PASS | 5/6 |

The new check trimmed one answer in run 9 (19 opportunities) and one in run 11 (18). In run 11 the APFS Number guardrail also caught one unknown number (F2025073388) in another case, and Claude's rewrite fixed it.

**What this shows:**
- **T1 is fixed.** It passed 6 of 6 runs with the code check. Before, it passed 2 of 3 with the prompt alone. The check trimmed an answer in 3 of those 6 runs, so the model still often goes over 15 on its own, and the code check is doing real work. The trim log line doesn't name the test case, so these trims are most likely, but not confirmed, to be T1.
- **T2, T3 and T6 passed every run** (9 of 9 for each).
- **T4 and T5 still fail now and then** (T4 once and T5 once in runs 9–11). The evaluation doesn't save replies, so I can't yet tell whether these are more wording misses, like the "isn't known" case, or real mistakes. A next step is to have `evaluate_dhs.py` save each reply alongside the PASS/FAIL line, so failures can be read instead of guessed at.

**Saving replies.** With `--save FILE`, `evaluate_dhs.py` now also writes every reply, with its request, expected behavior and result, to a Markdown file next to the results (for example `dhs-eval-12-replies.md`). The API key is redacted from saved replies in case a reply ever contains it. The first run with this, `dhs-eval-12.txt`, passed 6 of 6, so there was no failure to read yet. Future T4 or T5 failures can be read in the reply file to tell a wording miss from a real mistake.
