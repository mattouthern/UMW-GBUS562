# DHS Forecast Assistant

This tool lets business development staff ask plain-language questions about the Department of Homeland Security's Acquisition Planning Forecast System (APFS) forecast. They can see what's new or changed since the last download, and find opportunities that fit their company's capabilities. They no longer need to filter and sort the spreadsheet by hand.

## How it works

| Part | File | What it does |
|---|---|---|
| Load and compare | `forecast_db.py` | Loads each Excel download into SQLite as a dated snapshot, matching records by APFS Number. It records which opportunities are new, which were removed, and which fields changed. It also cleans the data: splits NAICS code and title, splits agency and office, and turns dollar ranges into numbers. No AI is used here. |
| Company profile | `profile.json` | The company's NAICS codes, small business certifications, contract vehicles, preferred agencies and states, dollar range, capability keywords, and past performance. The included profile is a **sample** for a fictional IT services firm. |
| Tools | `forecast_mcp_server.py` | A read-only MCP server with six tools: `get_forecast_overview`, `get_company_profile`, `search_opportunities`, `shortlist_for_profile`, `get_opportunity`, `list_changes`. |
| Assistant | `assistant.py` | A chat assistant powered by Claude (`claude-opus-5-5`). It calls the MCP tools to answer questions, rates each shortlisted opportunity as a strong, possible, or weak fit with a reason, and cites every opportunity by APFS Number. |

## Setup

From the top of the repository:

```bash
.venv/bin/pip install -r capstone/requirements.txt
```

The assistant reads the Anthropic API key from the `API_KEY` environment variable (a Codespaces secret). The key is never stored in any file.

## Use

**1. Load each new download.** Download the forecast from the APFS site, upload it to `capstone/dhs-forecast/` (any file name), then run:

```bash
.venv/bin/python capstone/forecast_db.py load       # loads any new downloads in dhs-forecast/
.venv/bin/python capstone/forecast_db.py status     # snapshots loaded
.venv/bin/python capstone/forecast_db.py changes    # what changed in the latest load
```

- **What gets loaded:** `load` picks up every download it hasn't seen before and loads them oldest first, using the latest "Forecast Published" date in each file. Files are recognized by their contents, so renaming one or running `load` twice won't load anything twice.
- **Older downloads:** a download older than the newest one already loaded is skipped, so the change history stays in order.
- **One specific file:** run `load path/to/file.xlsx` to load just that file.
- **Change history:** the first load creates the baseline. Every later load records the changes since the previous one.
- **Committing:** after loading, commit both the new download and `capstone/forecast.db` so the history carries over to new codespaces.

**2. Ask questions:**

```bash
.venv/bin/python capstone/assistant.py                       # chat
.venv/bin/python capstone/assistant.py --ask "What's new since the last download that fits us?"
.venv/bin/python capstone/assistant.py --profile my_company.json
```

Example questions:
- Which opportunities are the best fit for our company?
- What SDVOSB set-asides at CBP or TSA over $5M are expected in the next 6 months?
- What's new since the last download, and which of those fit us?
- Did any award dates slip in the latest update?
- Find cybersecurity work even if it isn't listed under 541512.
- Show me the details and contacts for F2026075596.

**Using the tools from Claude Desktop or Claude Code:** `forecast_mcp_server.py` is a standard stdio MCP server. Add it with the command `<repo>/.venv/bin/python` and the argument `<repo>/capstone/forecast_mcp_server.py`.

## Human oversight

- **Draft-only.** The assistant only reads and summarizes. It never contacts anyone or submits anything.
- **Answers come from the data.** Every opportunity it mentions comes from a tool result and is cited by APFS Number, so users can check it against the original record.
- **Contacts are shown only on request.** Government contact details (names, emails, phones) are left out unless the user asks for them.
- **Caveats are built in.** It says when blank or TBD fields affect an answer, and reminds users that forecasts change and are not solicitations.
- **People make the decisions.** All bid/no-bid decisions remain with the user.

## Data notes

- `forecast.db` is committed to git, so the snapshot and change history carry over to new codespaces. `logs/` is generated when the tool runs and is ignored by git.
- About half the records have a blank or "TBD" small business program. The assistant treats those as "eligibility not yet known", not as excluded.
- Changes to "Forecast Published" dates are not reported as changes, because those dates change on every republish.
