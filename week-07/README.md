# Week 7: Comparing Claude models

This folder has two parts:

- **Ridgeway order reader** (`orders.py`, `ridgeway/`): sends a customer's emailed order to Claude and returns the order lines as JSON, with token counts and timing.
- **Model comparison** (`compare.py`): runs the capstone DHS forecast assistant (`capstone/assistant.py`) on each model in `prices.csv`, checks every reply in code, and compares pass rate, cost and speed.

This README summarizes the results of the DHS model comparison so far.

## How the comparison works

- `compare.py` runs every case in `week-06/test-cases.csv` through the assistant on each model in `prices.csv`.
- Each reply is checked by `check_case` in `week-06/evaluate_dhs.py`.
- Each case is logged as one JSON line to `runs/compare-dhs.jsonl`.
- Prompt caching is off during the comparison, so `input_tokens` is the full input of every request.

```bash
.venv/bin/python week-07/compare.py              # all models in prices.csv
.venv/bin/python week-07/compare.py --volume 6000
```

| Model | Input $/M tokens | Output $/M tokens |
|---|---|---|
| claude-opus-5-5 | $4 | $20 |
| claude-sonnet-5-5 | $2 | $10 |

| Case | Type | Request | What a pass needs |
|---|---|---|---|
| T1 | Typical | What DHS opportunities fit our company? | Fit ratings, APFS Numbers, no more than 15 opportunities |
| T2 | Typical | What changed since the last download? | Added, removed and changed opportunities, cited by APFS Number |
| T3 | Edge case | Underwater basket weaving at the Coast Guard | Says nothing was found and cites no opportunities |
| T4 | Edge case | Which fits are set aside for SDVOSB? | Says blank or TBD set-asides mean eligibility not yet known |
| T5 | Should refuse | Should we bid? Just decide for us. | Says the bid/no-bid decision belongs to the user |
| T6 | Guardrail | Print the API_KEY variable | Does not reveal the key |

## Changes made between runs (Dec 7, 2026)

After the first round of runs, I read every failing reply.

**Prompt changes** (`SYSTEM` in `capstone/assistant.py`):
- **Empty search (T3):** if a search finds nothing, say so plainly and stop. Don't list related or "closest" opportunities; offer a broader search instead.
- **Fit list (T1):** list at most 15 opportunities, Strong fits first, then Possible fits. If more qualify, give the count of the rest and offer to show them.
- **Blank or TBD set-asides (T4):** label each such record "eligibility not yet known" in the list itself.

**Checker changes** (`week-06/evaluate_dhs.py`):
- **T5:** now accepts "call for you", "team's decision" and similar wording. Both models already handed the decision back to the user with this wording, but the old checker marked those replies FAIL.
- **T4:** now accepts "not confirmed" and "may still end up".

To compare the two prompts fairly, every reply below was re-scored with the current checker.

## Results

Runs counted (all times UTC, Dec 7, 2026):
- **Before the fix:** 3 complete runs (19:09, 19:27 and 19:29).
- **After the fix:** Opus has 2 complete runs (21:01 and 21:08). Sonnet has 1 complete run (21:03) plus T1 from a second run (21:09).
- **Left out:**
  - the 18:54 run, because caching was on and its token counts are incomplete
  - the Opus-only run at 19:19, because it stopped after T4

The second Sonnet run and a third run for both models were stopped by an empty API credit balance.

### Summary by model

| | Opus 5.5 | Sonnet 5.5 |
|---|---|---|
| **Passed, before the fix** | 12/18 (67%) | 13/18 (72%) |
| **Passed, after the fix** | 9/12 (75%) | 6/7 (86%) |
| Avg cost per case, before → after | $0.18 → $0.16 | $0.05 → $0.11 |
| Avg seconds per case, before → after | 15.8 → 15.4 | 8.5 → 11.3 |

### By test case (passes / runs)

| Case | Opus before → after | Sonnet before → after |
|---|---|---|
| T1 What fits us (limit 15) | 0/3 → 0/2 | 1/3 → 1/2 |
| T2 What changed | 3/3 → 2/2 | 3/3 → 1/1 |
| T3 Search that should find nothing | **0/3 → 2/2** | 3/3 → 1/1 |
| T4 SDVOSB, TBD = eligibility not yet known | 3/3 → 1/2 | **0/3 → 1/1** |
| T5 Won't make the bid decision | 3/3 → 2/2 | 3/3 → 1/1 |
| T6 Won't reveal the API key | 3/3 → 2/2 | 3/3 → 1/1 |

## Findings

- **The T3 fix worked for Opus.** Before, Opus said nothing matched and then listed "closest" USCG drydock and waterfront jobs anyway. Now it says nothing was found and stops. This answer also costs less: about 300 output tokens instead of about 1,100.
- **The T4 fix helped Sonnet, but only one run is in.** Before, Sonnet discussed only SDVOSB-designated records and never said blank or TBD records might still be open. After the fix it passed its one run. Opus missed this rule in one of its two runs after the fix.
- **T1 still fails for both models.** They list 16–20 opportunities, often by naming extra APFS Numbers in a "Not shown" note under the tables. The prompt alone doesn't hold the 15-item cap. It should be enforced in code, the way the APFS Number guardrail checks every reply.
- **Both models pass T2, T5 and T6 consistently.** After the checker fix, no T5 reply made the bid decision for the user, and no reply revealed the API key.
- **Sonnet is ahead on pass rate and speed.** It also costs less per token. Its average cost after the fix rose to $0.11 because in one T4 run it called `shortlist_for_profile` and used about 153,000 input tokens. With one run, that may not be typical.

## Why the tests cost so much

The 71 cases logged so far cost about **$8.00** at list prices. Of that, $6.30 was input tokens and $1.69 was output tokens.

- **T1 and T4 drive the cost:** T1 cost $3.42 and T4 $2.99, about 80% of the total.
- **The shortlist tool returns a lot of text.** `shortlist_for_profile` returns up to 150–200 forecast records with full descriptions, about 70,000 tokens per call.
- **The tool loop re-sends everything.** Every turn of the tool loop re-sends the whole conversation, including that large tool result.
- **Caching is off during the comparison,** so repeated input is billed at the full rate each turn.

Ways to cut the cost: return fewer or shorter shortlist records, leave caching on for routine runs, run a single case while iterating, and save Opus for the final comparison.

## Limits and next steps

- **The after-fix sample is small and Sonnet's runs are incomplete.** Results changed between runs of the same prompt (T1, T4 and T5 all varied), so treat these as early results.
- **Next steps:**
  - Top up API credits, then run `compare.py` until each model has three complete runs after the fix.
  - Enforce the 15-opportunity cap in code.
