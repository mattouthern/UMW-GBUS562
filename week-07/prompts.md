# Prompts

## Model comparison prompt

Tell me how you would modify week-07/compare.py so that it runs every row of test-cases.csv through evaluate_dhs.py on the models included in compare.py and checks each result in code. For each case, append one line of JSON to week-07/runs/compare.jsonl with timestamp, model, case_id, input, output, input_tokens, output_tokens, seconds, and result (PASS or FAIL). For each model, print one line per case: the id, PASS or FAIL, and the reason for a FAIL. End with a table, one row per model: passed, average cost per order from prices.csv, average seconds, and monthly cost at --volume orders a month (default 6000).

## Follow-up: log file and defaults

Use the separate file and go ahead with the defaults.

This prompt decided:

- **Separate log file.** Results go to `week-07/runs/compare-dhs.jsonl`, not `compare.jsonl`, so the DHS records don't mix with the earlier Ridgeway order records.
- **Models.** `--models` is optional and defaults to every model in `prices.csv` (`claude-opus-5-5` and `claude-sonnet-5-5`).
- **Model setting.** `capstone/assistant.py` gained an optional `model` argument so the comparison can run the assistant on each model. The assistant still defaults to `claude-opus-5-5`.
- **Reuse the checks.** `compare.py` uses `check_case` from `week-06/evaluate_dhs.py`, so the pass/fail rules live in one place.
- **Cost.** Cost includes cached tokens: cache reads at 0.05x and cache writes at 1.25x the input price.
- **Key safety.** The API key is replaced with `[REDACTED]` before any reply is written to the log.

## Follow-up: prompt caching

Can you leave prompt caching off?

This prompt decided:

- `capstone/assistant.py` gained a `cache` option (on by default), so the capstone assistant and `evaluate_dhs.py` still use caching.
- `compare.py` runs with caching off, so `input_tokens` in the log is the full input of every request.

## Follow-up: billing and login errors

Please fix compare.py so it stops on billing and login errors and remove the error records.

This prompt decided:

- A billing error (empty credit balance) or a login or permission error stops the run with a clear message. That case is not logged, and no summary table is printed. A rejected API key already stopped the run in `capstone/assistant.py`.
- Other API errors, such as a rate limit, still count as FAIL and are logged, but are left out of the average cost and time. The output then says how many cases ended in an error.
- The 20 error records left by the credit-balance failure were removed from `runs/compare-dhs.jsonl`.
