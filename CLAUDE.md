# CLAUDE.md

Guidance for Claude Code when working in this repository.

## About this project

- This is the GitHub repo `UMW-GBUS562`, coursework for **GBUS 562: AI Language Models** at the University of Mary Washington.
- The goal of the course work here is building software tools that use large language models (mainly Claude).
- Work is organized into weekly folders (`week-01/`, `week-02/`, ...). Each new week gets its own folder and a link in the "Weekly Material" list in `README.md`.
- `week-01/` holds last week's work: a Connect Four browser game (`connect-four.html`) with a two-player mode.

## Anthropic API key

- The Anthropic API key is stored as a **GitHub Codespaces secret** and is available in the codespace as the environment variable **`API_KEY`**.
- Use this key whenever we build something that connects to Claude. Read it from the environment at runtime, for example:
  - Python: `anthropic.Anthropic(api_key=os.environ["API_KEY"])`
  - JavaScript: `new Anthropic({ apiKey: process.env.API_KEY })`
- Note: the Anthropic SDKs look for `ANTHROPIC_API_KEY` by default, so always pass `API_KEY` explicitly (or map it: `export ANTHROPIC_API_KEY="$API_KEY"`).

## Security rules for the API key (always follow)

- **NEVER publish the API key to GitHub.** Never commit it, push it, or put it in a PR, issue, or comment.
- Never hard-code the key in any file (source code, HTML, notebooks, config, docs, or examples).
- Never print, echo, or log the key's value in terminal output, and never include it in artifacts or shared pages.
- Do not put the key in client-side code (e.g., browser HTML/JS) where anyone could read it. Browser apps that call Claude need a small server-side piece that holds the key.
- If a `.env` file is ever used, make sure it is listed in `.gitignore` before creating it.
- Before every commit, check the staged changes (`git diff --cached`) to confirm no secrets are included.

## AGENT_EMAIL secret (always follow)

- `AGENT_EMAIL` is a **GitHub Codespaces secret** that codespaces for `UMW-GBUS562` can access as an environment variable.
- Programs in this repository may read `AGENT_EMAIL` from the environment at run time (e.g., Python: `os.environ["AGENT_EMAIL"]`).
- **Claude must never open it itself**: never print, echo, `env`/`printenv`, log, or otherwise read or display its value in terminal commands or output.
- Never write its contents to any file (source code, config, drafts, logs, docs, notebooks, artifacts), and never commit or publish it.

## Capstone: DHS forecast tools (dhs-forecast MCP server)

- The `dhs-forecast` MCP server (`capstone/forecast_mcp_server.py`, registered in `.mcp.json`) gives read-only access to the DHS APFS forecast database, `capstone/forecast.db`. Use its tools to answer questions about DHS contract opportunities, fit with the company profile (`capstone/profile.json`), and changes between downloads.
- If the user mentions a new download, first run `.venv/bin/python capstone/forecast_db.py load`. It loads any new files in `capstone/dhs-forecast/`.
- When answering with these tools, follow the same rules as `capstone/assistant.py`:
  - Answer only from tool results. Never invent opportunities, dates, dollar amounts, or contacts. If a search finds nothing, say so.
  - Cite every opportunity by APFS Number and title.
  - For "what fits us" questions, call `get_company_profile` and then `shortlist_for_profile`. Read each candidate's description and rate it Strong, Possible, or Weak fit, with a one-line reason tied to the profile. Judge fit by the description, not only the NAICS code.
  - Treat a blank or "TBD" small business program or set-aside as "eligibility not yet known", not as excluded, and say so when it matters.
  - Dollar values are ranges. Report Award Quarter as listed; don't convert it.
  - Include government contact details only when the user asks for them.
  - Remind the user, once per answer, that forecasts change often and are not solicitations. The user makes all bid/no-bid decisions and contacts the government themselves.
  - Keep answers short: a one-sentence summary, then a list or table of no more than 15 opportunities unless the user asks for more.

## Python environment

- Always use .venv for running Python and installing packages.
