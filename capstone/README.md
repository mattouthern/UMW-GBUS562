# DHS Forecast Assistant

## What It Does

Business development staff at small government contractors track the Department of Homeland Security's Acquisition Planning Forecast System (APFS) forecast to find upcoming contracts worth pursuing. The forecast is a large spreadsheet that DHS republishes often, so staff spend hours filtering and sorting it by hand and comparing each new download with the last one to spot what changed.

This tool lets them ask plain-language questions about the forecast instead. They can see what's new or changed since the last download, and find opportunities that fit their company's capabilities. They no longer need to filter and sort the spreadsheet by hand.

One command does the whole job: it loads any new forecast download, answers the question for the company in `profile.json`, prints the answer, saves it as a Markdown report to share, and records the request in a run log. Claude rates each opportunity as a Strong, Possible, or Weak fit with a reason, and cites every one by APFS Number so it can be checked. The tool only reads and summarizes; people make every bid/no-bid decision.

## Demo

**Video:** A video demonstration can be viewed at `capstone/demo/GBUS562 Demo.mp4`.

![The DHS Forecast Assistant web page, showing the "How to use this tool" guide and the saved searches drop-down.](images/dhs-forecast-tool.png)

![How the DHS Forecast Assistant works: a download is loaded into forecast.db, Claude answers questions through read-only MCP tools, code checks the answer, and the answer is saved as a report and logged.](images/how-it-works.svg)

## How to Run

### Setup

From the top of the repository:

```bash
.venv/bin/pip install -r capstone/requirements.txt
```

The assistant reads the Anthropic API key from the `API_KEY` environment variable (a Codespaces secret). The key is never stored in any file.

### Command line

**1. Add each new download.**

1. **Upload it (you do this).** Download the forecast from the [DHS Acquisition Planning Forecast System (APFS) page](https://www.dhs.gov/advance-acquisition-planning-forecast-contract-opportunities) and upload it to `capstone/dhs-forecast/` (any file name). **Upload the Excel (`.xlsx`) version, not the CSV.** The tool reads only `.xlsx` files and ignores any other file in the folder without a message.
2. **Run the assistant (it loads the file).** Each time `assistant.py` starts, it loads any new downloads and prints a `[load]` line with the number of new, removed and changed records, or the reason a file was skipped. You don't need to run anything else first.
3. **Commit (you do this).** After the download is loaded, commit both the new download and `capstone/forecast.db` so the history carries over to new codespaces. The tool doesn't run git.

How loading works:

- **What gets loaded:** every download not loaded before, oldest first, by the latest "Forecast Published" date in each file. Files are recognized by their contents, so renaming a file or loading it twice won't add it twice.
- **Older downloads:** a download older than the newest one already loaded is skipped, so the change history stays in order.
- **Change history:** the first load creates the baseline. Every later load records the changes since the previous one.

*Optional:* to load or inspect the data without running the assistant, use `forecast_db.py`. You don't need these commands; the assistant gets changes through its own tools.

```bash
.venv/bin/python capstone/forecast_db.py load                     # load any new downloads now
.venv/bin/python capstone/forecast_db.py load path/to/file.xlsx   # load just one file
.venv/bin/python capstone/forecast_db.py status                   # snapshots loaded
.venv/bin/python capstone/forecast_db.py changes                  # what changed in the latest load
```

**2. Ask questions (one command):**

```bash
.venv/bin/python capstone/assistant.py --run whats-new       # a saved search: what's new and what fits us
.venv/bin/python capstone/assistant.py --ask "Any new TSA cyber work?"
.venv/bin/python capstone/assistant.py --save tsa-cyber --ask "Any new TSA cyber work?"   # save, then run
.venv/bin/python capstone/assistant.py --searches             # list saved searches
.venv/bin/python capstone/assistant.py                       # chat
.venv/bin/python capstone/assistant.py --profile my_company.json
```

- `--ask` and `--run` print the answer and save it as a report in `capstone/reports/`.
- In chat, type `run NAME` for a saved search, `searches` to list them, `save NAME` to save your last question, `export` to save the last answer as a report, `new` to start over, and `quit` to exit.
- Answers that Claude declined, or that the guardrail withheld, are not saved as reports.

**Saved searches.** `saved_searches.json` maps a short name to a plain-language question:

```json
{
  "whats-new": "What's new or changed in the forecast since the last download, and which of it fits us?",
  "best-fits": "Which opportunities in the current forecast are the best fit for our company?"
}
```

Edit the file directly, or add one with `--save NAME --ask "question"` (or `save NAME` in chat, which saves your last question). Names use lowercase letters, numbers and dashes.

Example questions:
- Which opportunities are the best fit for our company?
- What SDVOSB set-asides at CBP or TSA over $5M are expected in the next 6 months?
- What's new since the last download, and which of those fit us?
- Did any award dates slip in the latest update?
- Find cybersecurity work even if it isn't listed under 541512.
- Show me the details and contacts for F2026075596.

### Web app

`web.py` runs the same assistant as a web page. It uses the same model, MCP tools, APFS Number check, saved searches, reports and run log. `assistant.py` is unchanged, and the command line still works.

**Run it** (from the top of the repository, after the setup above):

```bash
.venv/bin/python capstone/web.py                      # port 8000
.venv/bin/python capstone/web.py --port 8001 --profile my_company.json
```

At startup it loads any new download, the same way `assistant.py` does. Wait for `[web] Ready.` in the terminal, then open the **Ports** tab in VS Code and click the globe icon next to port 8000. Press Ctrl+C in the terminal to stop it.

**On the page:**

- **How to use this tool:** instructions and example questions. The panel is open the first time and can be collapsed.
- **Saved searches:** pick one from the drop-down and click **Run**.
- **Ask a question:** type it and click **Send** (or press Ctrl+Enter). Follow-up questions remember the conversation.
- **Save last question as search:** names your last question so it appears in the drop-down. It is saved to `saved_searches.json`.
- **Export report:** saves the last answer to `reports/` and downloads a copy.
- **New conversation:** starts over.

Tool calls (`[tool 1] search_opportunities …`) are printed in the terminal, not on the page.

**Keep the port Private.** The API key stays on the server and is never sent to the page. The page has no login of its own, though, so anyone who can open it can ask questions on your key. Codespaces forwards ports as **Private** (only you, signed in to GitHub) by default. Don't change the port's visibility to Public. The server listens on `127.0.0.1` only. The app is built for one user: there is one conversation, and it answers one question at a time.

**For reviewers (for example, an instructor):** open a Codespace on this repository, add your own Anthropic API key as a Codespaces secret named `API_KEY`, install the requirements, and run `web.py` as above. The app runs privately in your own Codespace, and its questions use your key.

## Additional Information

### How it works

| Part | File | What it does |
|---|---|---|
| Load and compare | `forecast_db.py` | Loads each Excel download into SQLite as a dated snapshot, matching records by APFS Number. It records which opportunities are new, which were removed, and which fields changed. It also cleans the data: splits NAICS code and title, splits agency and office, and turns dollar ranges into numbers. No AI is used here. |
| Company profile | `profile.json` | The company's NAICS codes, small business certifications, contract vehicles, preferred agencies and states, dollar range, capability keywords, and past performance. The included profile is a **sample** for a fictional IT services firm. |
| Tools | `forecast_mcp_server.py` | A read-only MCP server with six tools: `get_forecast_overview`, `get_company_profile`, `search_opportunities`, `shortlist_for_profile`, `get_opportunity`, `list_changes`. |
| Assistant | `assistant.py` | The one command you run, powered by Claude (`claude-sonnet-5-5`). It loads any new download, calls the MCP tools to answer questions, rates each shortlisted opportunity as a strong, possible, or weak fit with a reason, and cites every opportunity by APFS Number. It saves each answer as a Markdown report and logs every request. |
| Web app | `web.py`, `web.html` | The same assistant as a web page: a saved-search drop-down, a chat box, and save, export and new-conversation buttons. See [Web app](#web-app). |
| Saved searches | `saved_searches.json` | Questions you ask often, saved by name (for example `whats-new`). Edit the file or use `--save`. |
| Reports | `reports/` | One Markdown file per answer, to share. Created by the tool. Every report is committed to git. |
| Run log | `runs/log.jsonl` | One JSON line per request: timestamp, model, input, output, input_tokens, output_tokens, seconds. Written only by the tool; never edit it by hand. |

### What changed in this version (December 2026)

- **One command.** `assistant.py` loads new downloads from `dhs-forecast/` each time it starts, so you no longer run `forecast_db.py load` first.
- **New model.** The assistant now uses `claude-sonnet-5-5` instead of `claude-opus-5-5`. In the week-07 comparison it passed more test cases at lower cost and in less time. The refusal fallback (`fallbacks: "default"`) is unchanged.
- **Saved searches.** Questions you ask often are saved by name in `saved_searches.json` and run with `--run NAME` (or `run NAME` in chat). Four come with the tool: `whats-new`, `best-fits`, `date-changes`, `set-asides-preferred`.
- **Shareable reports.** Each answer is saved as a Markdown file in `reports/`, with the company, date, the two downloads compared, the question, and the forecast disclaimer.
- **Run log.** Every request adds one JSON line to `runs/log.jsonl` (see [Run log](#run-log)).
- **"What's new" answers fit the company.** A plain question such as "What's new in the forecast?" now always rates the new records against the company profile, explains changed records that matter, and gives counts for the rest.
- **Errors no longer end the program.** An API error (for example a rejected key or a rate limit) is shown and logged, and chat keeps going. The message includes the status code, such as `(401)`, which `week-07/compare.py` uses to stop a comparison early.

### Run log

Each time the assistant handles a request, it appends one line of JSON to `capstone/runs/log.jsonl`:

| Field | Meaning |
|---|---|
| `timestamp` | When the request finished (local time with UTC offset) |
| `model` | The model that answered (`claude-sonnet-5-5`, or the fallback model if one was used) |
| `input` | The question (for a saved search, its question text) |
| `output` | The answer the user saw, or the error message if the request failed |
| `input_tokens` | All input Claude read: uncached, written to cache, and read from cache |
| `output_tokens` | Output tokens |
| `seconds` | Time spent in Claude calls |

- **What counts as one request:** one question is one line, even when it takes several Claude calls (tool calls, or the guardrail asking Claude to fix an answer). The tokens and seconds are totals across all of them.
- **Failed and interrupted requests are logged too.** Their counts include only the Claude calls that finished.
- **The log is the record of what the tool really did.** Only the tool writes it; never edit it by hand. It is committed to git. It holds no secrets: the API key is never written to it.
- The week-06 and week-07 evaluation programs reuse the `Assistant` class but keep their own run files, so their runs are not in this log.

### Using the tools from Claude Desktop or Claude Code

`forecast_mcp_server.py` is a standard stdio MCP server. Add it with the command `<repo>/.venv/bin/python` and the argument `<repo>/capstone/forecast_mcp_server.py`.

### Human oversight

- **Draft-only.** The assistant only reads and summarizes. It never contacts anyone or submits anything.
- **Answers come from the data.** Every opportunity it mentions comes from a tool result and is cited by APFS Number, so users can check it against the original record.
- **Checks in code.** Before an answer is shown, code checks two things:
  - Every APFS Number it cites must exist in `forecast.db`. If one doesn't, Claude gets one chance to fix the answer; otherwise the answer is withheld.
  - It may cite at most 15 opportunities. If it cites more, Claude gets one chance to trim the list, giving counts for the rest, unless the user asked for more. An answer is never withheld just for being long.
- **Contacts are shown only on request.** Government contact details (names, emails, phones) are left out unless the user asks for them.
- **Caveats are built in.** It says when blank or TBD fields affect an answer, and reminds users that forecasts change and are not solicitations.
- **People make the decisions.** All bid/no-bid decisions remain with the user.
- **Reports carry the same caveats.** Every saved report ends with the reminder that forecasts change, are not solicitations, and should be checked in APFS by APFS Number.
- **Every request is recorded.** The run log shows each question, the answer given, and what it cost, so anyone can review what the tool did.

### Data notes

- `forecast.db` and `runs/log.jsonl` are committed to git, so the history carries over to new codespaces. `logs/` (MCP server output) is ignored by git. Every report in `reports/` is committed too, whether it came from `assistant.py` or the web app: commit new reports along with the other changes.
- About half the records have a blank or "TBD" small business program. The assistant treats those as "eligibility not yet known", not as excluded.
- Changes to "Forecast Published" dates are not reported as changes, because those dates change on every republish.
