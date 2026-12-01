# Prompts

## Evaluation prompt

Build an evaluation program to test the performance an output of the dhs-forecast tool in capstone. It runs every row of test-cases.csv through the dhs-forecast assistant located in the capstone folder and checks each reply in code. Print one line per case: PASS or FAIL, and the reason for each FAIL. End with the number passed. Add a --save option that writes the same output to a file I name, and save this run's output to week-06/runs/dhs-eval-1.txt.

## Guardrail prompt

Add one guardrail to capstone/assistant.py, in code, not in the prompt. After Claude replies, verify that the APFS number appears in forecast.db. Tell me the command to rerun the evaluation, saving to week-06/runs/dhs-eval-2.txt.
