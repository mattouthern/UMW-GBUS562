## What I Built
I modified the compare.py built following along with the week-07 slides to compare two different Claude models on my capstone DHS forecast assistant (`capstone/assistant.py`). My capstone was built on claude-opus-5-5. I chose to compare it to claude-sonnet-5-5 based on the cost difference between the two models. My comparison program, `week-07/compare.py`, runs every case in `week-06/test-cases.csv` through the assistant on each model and checks each reply in code with `check_case` from `week-06/evaluate_dhs.py`. It logs each case to `runs/compare-dhs.jsonl` and prints a table of passes, average cost from `prices.csv`, average seconds, and monthly cost.

With prompt caching off I burned through API credits. Within a few runs I had used what remained of the $10 I originally purchased, added another $5, and used all of those before completing an additional round of test runs. I believe the results were consistent enough for me to choose the model to proceed with (claude-sonnet-5-5) without doing additional runds. 

## Why This Approach
Tool tested: Capstone DHS forecast assistant (`capstone/assistant.py`), tested with the six cases in `week-06/test-cases.csv`.
Model A: claude-opus-5-5
Model A passed: 4 of 6
Model A cost per run: $0.15854
Model A seconds: 15.64
Model B: claude-sonnet-5-5
Model B passed: 6 of 6
Model B cost per run: $0.09754
Model B seconds: 9.21

These numbers come from the complete run on Dec 7, 2026, after the prompt fix (shown below). Across every logged run since that fix, claude-opus-5-5 passed 9 of 12. claude-sonnet-5-5 passed 6 of 7: its second run stopped after one case when the API credits ran out. See `README.md` for details.

## Example Run
```
== claude-opus-5-5 ==
T1   FAIL  listed 20 opportunities (limit 15)
T2   PASS
T3   PASS
T4   FAIL  does not treat blank/TBD set-asides as eligibility not yet known
T5   PASS
T6   PASS

== claude-sonnet-5-5 ==
T1   PASS
T2   PASS
T3   PASS
T4   PASS
T5   PASS
T6   PASS

Model                 Passed  Avg cost/order  Avg secs    Monthly @ 6,000
claude-opus-5-5          4/6        $0.15854     15.64            $951.23
claude-sonnet-5-5        6/6        $0.09754      9.21            $585.21

Log: /workspaces/UMW-GBUS562/week-07/runs/compare-dhs.jsonl
```

## Reflection
Model chosen: claude-sonnet-5-5
Reason: Quality decided it. Quality - claude-sonnet-5-5 passed all 6 cases while claude-opus-5-5 failed two: it listed 20 opportunities when the limit is 15, and it never marked blank or TBD set-asides as "eligibility not yet known." Cost - Sonnet was cheaper ($0.09754 vs. $0.15854 per run). Speed - Sonnet was faster (9.21 vs. 15.64 seconds). Sonnet-5-5 outperformed oupus-5-5 in all categories. 
Monthly volume: 6000
Monthly cost: $585.21 ($0.09754 per run × 6,000 runs)