## What I Built
I built the DHS Forecast Assistant. It lets business development staff ask plain-language questions about the Department of Homeland Security's APFS contract forecast instead of filtering the spreadsheet by hand. `forecast_db.py` loads each Excel download into SQLite and records which opportunities are new, removed or changed. A read-only MCP server gives Claude six tools to search that data and shortlist records against the company profile. Claude answers each question, rates every shortlisted opportunity as a Strong, Possible or Weak fit with a reason, and cites each one by APFS Number.

The tool changed a lot as I built it. It started as a chat program on claude-opus-5-5. After the week-07 model comparison, I switched to claude-sonnet-5-5, which passed more test cases at lower cost and in less time. I then made it a single command that loads new downloads by itself, and added saved searches, a Markdown report for each answer, and a run log of every request. Later I added a web page version. Evaluation runs showed the prompt alone didn't reliably follow every rule, so I added checks in code: every APFS Number cited must exist in the database, and an answer may cite at most 15 opportunities.

## Why This Approach
Techniques: Prompt engineering, RAG, an agent, and an MCP server. Prompt engineering: the system prompt sets the rules the job depends on, such as citing every APFS Number, treating a blank or TBD set-aside as "eligibility not yet known", showing contacts only on request, and reminding users that forecasts are not solicitations. RAG: the forecast has hundreds of records and changes with every download, so Claude must answer from records pulled out of `forecast.db` for each question rather than from memory. The records are retrieved with keyword and field filters in SQLite rather than vector search, because the forecast is structured data with fixed fields. An agent: questions vary widely ("what's new", "best fits", "did dates slip", one specific record), so Claude decides which tools to call and in what order. An MCP server: it gives Claude read-only, structured access to the database through a standard interface, and the same tools also work from Claude Desktop and Claude Code.
Human oversight: Draft-only. The tool only reads and summarizes; it never contacts a contracting officer or submits anything to DHS. That's the right level because forecasts change often and are not solicitations, and bid/no-bid decisions carry real cost and risk for the company. Every answer cites APFS Numbers so a person can check each record in APFS, and all decisions stay with people.

## Business Case
Who uses it: Business development staff at a small government contractor. One business development manager runs a few questions a day, plus a "what's new" check after each new forecast download, for about 100 requests a month.
Problem: Today staff download the full APFS spreadsheet (666 opportunities and 29 columns) and filter, sort and compare it with the last download by hand, which takes about 2 hours a week. It also leads to mistakes: more than half of the records have a blank or "TBD" small business program, dollar values are text ranges, and real fit depends on reading each description, so relevant opportunities listed under an unexpected NAICS code get missed.
Model: claude-sonnet-5-5.
Prices used: $2.00 per million input tokens and $10.00 per million output tokens.
Cost per run: $0.0999. The 10 claude-sonnet-5-5 runs in `runs/log.jsonl` averaged 41,290 input tokens and 1,737 output tokens: (41,290 × $2.00 + 1,737 × $10.00) ÷ 1,000,000 = $0.0999. This is an upper bound, because the log counts cached input at the full input price.
Monthly volume: 100.
Monthly cost: $9.99 ($0.0999 × 100).

## Example Run
A real report saved by the tool, `reports/2026-12-09_185450_how-does-the-uscis-ibis-record.md` (run log timestamp 2026-12-09T18:54:28+00:00), pasted unedited:

````markdown
# DHS Forecast Report

- **Company:** Tidewater Digital Group (sample profile)
- **Date:** 2026-12-09 18:54
- **Forecast:** APFS_forecast_allRecords (4).xlsx (forecast published 2026-12-07); compared with APFS_forecast_allRecords (3).xlsx (forecast published 2026-12-04)
- **Question:** How does the USCIS IBIS record align with our company profile?

---

**Overall: Possible fit.** The work, eligibility, vehicle, agency and location match. The size is the main concern.

**F2026074005 – Immigration Biometrics and Identity Services (IBIS)**

| Area | Match | Detail |
|---|---|---|
| NAICS | Yes | 541512 is in your profile. |
| Capabilities | Yes | Cloud-based development, data analytics and DevSecOps match your cloud, software, application development and data analytics keywords. Your past performance includes a cloud migration of a case management system. |
| Eligibility | Yes | The record is a full SB set-aside, and you hold SB. |
| Vehicle | Yes | The record lists GSA Schedule, which you hold. |
| Agency | Yes | USCIS is a preferred agency. |
| Location | Yes | The place of performance is DC, one of your states. |
| Timing | n/a | Solicitation is estimated for 2027-01-04, about 4 weeks from today. Award is estimated for 2027-04-22 (Q2 2027). |
| Dollar range | **No** | $100M–$249M is well above your $500K–$50M range. |

**Gaps and risks**
- **Size:** The value is at least 2x your upper limit. You would likely need a teaming arrangement, as prime with partners or as a sub. The forecast doesn't say whether it will be a single award.
- **Biometrics and identity management:** This is not listed in your profile. Your capabilities and past performance don't show it.
- **Incumbent:** The record doesn't name one.
- **Short lead time:** Solicitation is estimated for early January.

Forecasts are planning information that often changes, and they are not solicitations. Whether to bid, and any contact with the government, is your decision. I can check the record's change history for date or dollar shifts.

---

*Forecasts are planning information that changes often; they are not solicitations. Check each record in APFS by its APFS Number. Bid/no-bid decisions and contact with the government are up to you. Generated with claude-sonnet-5-5.*
````

## Reflection
Failed run: 2026-12-07T21:09:44+00:00 (claude-sonnet-5-5, test case T1, "What DHS opportunities fit our company?", from the model comparison run log `week-07/runs/compare-dhs.jsonl`).
What went wrong: The answer listed 16 opportunities when the limit is 15. The model kept naming the weak fits it said it had left out, so it cited more APFS Numbers than a business development reader should have to check. The limit was set only in the prompt, and the prompt alone didn't hold it: T1 also failed in week-06 evaluation runs `dhs-eval-1`, `-2` and `-5` (17, 18 and 16 listed), even after I tightened the prompt to say weak fits are counted, not listed.
How I fixed it: I added a second check in code to `capstone/assistant.py` (commit `8025ab7`). After the APFS Number check, it counts the distinct APFS Numbers in the answer. If there are more than 15 and the user didn't ask for more, Claude gets one chance to trim the answer to the 15 best, Strong fits first, with counts for the rest. A trimmed answer must still pass the APFS Number check, and a long answer is never withheld. After the fix, T1 passed in all 7 evaluation runs (`dhs-eval-6` through `-12`).
Fixed run: 2026-12-09T23:29:18+00:00 (the same request in `runs/log.jsonl`. It listed exactly 15 opportunities, 7 strong and 8 possible, and counted the rest. Report: `reports/2026-12-09_232918_what-dhs-opportunities-fit-our-company.md`).
