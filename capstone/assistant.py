"""DHS forecast assistant: ask questions about the APFS forecast in plain language.

Claude answers by calling the read-only tools in forecast_mcp_server.py (search, profile
shortlist, record details, change tracking). It never sees the spreadsheet directly, and every
opportunity it mentions comes from a tool result and is cited by APFS Number.

Usage (from the top of the repository):
    .venv/bin/python capstone/assistant.py                     # chat
    .venv/bin/python capstone/assistant.py --ask "What's new since the last download?"
    .venv/bin/python capstone/assistant.py --profile other_company.json

Reads the Anthropic API key from the API_KEY environment variable (a Codespaces secret).
Load forecast downloads first with forecast_db.py.
"""

import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

import anthropic
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

HERE = Path(__file__).resolve().parent
SERVER = HERE / "forecast_mcp_server.py"
SERVER_LOG = HERE / "logs" / "mcp-server.log"
DB_FILE = HERE / "forecast.db"

# Guardrail: every APFS Number in a reply must exist in forecast.db.
APFS_RE = re.compile(r"\bF\d{10,}\b")
BLOCKED = ("I couldn't verify this answer against the forecast database, so I'm not showing "
           "it. Please ask again or narrow the question.")

MODEL = "claude-opus-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
MAX_TOOL_CALLS = 12  # per question
BETAS = ["server-side-fallback-2026-07-01"]

SYSTEM = """You are a federal business development analyst. You help a company's business \
development staff find and track contract opportunities in the Department of Homeland \
Security's Acquisition Planning Forecast System (APFS) forecast.

Today is {today}.

How to work:
- Answer only from tool results. Never invent opportunities, dates, dollar amounts, or \
contacts. If a search finds nothing, say so plainly and stop. Do not list related or \
"closest" opportunities; instead, offer a broader search the user can ask for.
- Cite every opportunity by its APFS Number (for example F2025069423) and title.
- For "what fits us" questions, call get_company_profile, then shortlist_for_profile, then \
read each candidate's description and rate it: Strong fit, Possible fit, or Weak fit, each \
with a one-line reason tied to the profile (capabilities, NAICS, certifications, vehicles, \
agency, size). List at most 15 opportunities in total, Strong fits first, then Possible \
fits. If more qualify, give the count of the rest and offer to show them. Summarize how \
many weak fits you left out. \
A record can fit even when its NAICS code isn't in the profile, and can be a poor fit even \
when it is - judge by the description.
- For "what changed" questions use list_changes, and explain what each change means for \
the user (for example, an award date that moved later gives more time to prepare).
- Small business program and set-aside are blank or "TBD" on many records. Treat those as \
"eligibility not yet known", not as excluded. Label each such record "eligibility not \
yet known" in the list itself.
- Dollar values are ranges, not exact amounts. The Award Quarter field is copied as listed \
in the forecast; don't convert it.
- Only include government contact details (names, emails, phones) when the user asks for \
them.

Remind the user, briefly and once per answer when relevant, that forecasts are planning \
information that often changes and are not solicitations. You recommend and explain; the \
user makes all bid/no-bid decisions and contacts the government themselves.

Keep answers short and scannable: a sentence of summary, then a list or table. No more \
than 15 opportunities in one answer unless the user asks for more."""


def client():
    key = os.environ.get("API_KEY")
    if not key:
        sys.exit("API_KEY is not set. Add it as a Codespaces secret and restart the codespace.")
    return anthropic.Anthropic(api_key=key)


def load_apfs_numbers():
    """All APFS Numbers in forecast.db, read in read-only mode."""
    with sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True) as db:
        return {r[0] for r in db.execute("SELECT DISTINCT apfs_number FROM records")}


def unknown_apfs(text, known):
    """APFS Numbers cited in text that are not in the database."""
    return sorted(set(APFS_RE.findall(text)) - known)


def mcp_to_claude_tool(tool):
    schema = dict(tool.input_schema or {})
    schema.setdefault("type", "object")
    schema.setdefault("properties", {})
    return {"name": tool.name, "description": tool.description or "", "input_schema": schema}


async def call_mcp_tool(session, name, args):
    result = await session.call_tool(name, args)
    text = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
    if not text and result.structured_content is not None:
        text = json.dumps(result.structured_content)
    return text, bool(result.is_error)


class Assistant:
    def __init__(self, session, tools, api, model=MODEL, cache=True):
        self.session = session
        self.model = model
        self.cache = cache
        self.tools = tools
        self.names = {t["name"] for t in tools}
        self.api = api
        self.messages = []
        self.system = SYSTEM.format(today=date.today().isoformat())
        self.tokens = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        self.known_apfs = load_apfs_numbers()

    def _create(self, **extra):
        if self.cache:
            extra["cache_control"] = {"type": "ephemeral"}
        try:
            response = self.api.beta.messages.create(
                model=self.model, max_tokens=MAX_TOKENS, system=self.system,
                messages=self.messages, tools=self.tools,
                output_config={"effort": EFFORT},
                betas=BETAS, fallbacks="default", **extra)
        except anthropic.AuthenticationError:
            sys.exit("Claude rejected the API key in API_KEY.")
        except anthropic.NotFoundError:
            sys.exit(f"Model '{self.model}' was not found.")
        except anthropic.RateLimitError:
            raise RuntimeError("Rate limit reached. Wait a moment and ask again.")
        except anthropic.APIStatusError as e:
            raise RuntimeError(f"Claude API error ({e.status_code}): {e.message}")
        except anthropic.APIConnectionError:
            raise RuntimeError("Could not connect to the Claude API.")
        u = response.usage
        self.tokens["input"] += u.input_tokens
        self.tokens["output"] += u.output_tokens
        self.tokens["cache_read"] += u.cache_read_input_tokens or 0
        self.tokens["cache_write"] += u.cache_creation_input_tokens or 0
        return response

    async def ask(self, question):
        """Answer one question, then check in code that every APFS Number it cites exists
        in forecast.db. If any doesn't, ask Claude once to correct the answer; if the
        correction still cites an unknown number, withhold the answer."""
        text = await self._answer(question)
        bad = unknown_apfs(text, self.known_apfs)
        if not bad:
            return text
        print(f"  [guardrail] unknown APFS Number(s): {', '.join(bad)}; asking for a fix",
              file=sys.stderr, flush=True)
        text = await self._answer(
            "Your answer cited APFS Number(s) that are not in the forecast database: "
            + ", ".join(bad) + ". Rewrite the answer using only APFS Numbers that appear "
            "in tool results. Do not mention the numbers that were not found.")
        bad = unknown_apfs(text, self.known_apfs)
        if bad:
            print(f"  [guardrail] still unknown: {', '.join(bad)}; answer withheld",
                  file=sys.stderr, flush=True)
            return BLOCKED
        return text

    async def _answer(self, question):
        """Run the tool loop for one question. Returns Claude's answer text."""
        self.messages.append({"role": "user", "content": question})
        calls = 0
        while True:
            extra = {"tool_choice": {"type": "none"}} if calls >= MAX_TOOL_CALLS else {}
            response = self._create(**extra)
            self.messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "refusal":
                return "Claude declined to answer this request."
            if response.stop_reason != "tool_use":
                text = "\n".join(b.text for b in response.content if b.type == "text").strip()
                if response.stop_reason == "max_tokens":
                    text += "\n\n[The answer was cut off. Ask a narrower question.]"
                return text
            results = []
            for block in (b for b in response.content if b.type == "tool_use"):
                if calls >= MAX_TOOL_CALLS:
                    text, is_error = (f"Tool limit of {MAX_TOOL_CALLS} calls reached for this "
                                      "question. Answer with what you have."), True
                elif block.name not in self.names:
                    text, is_error = f"Unknown tool: {block.name}", True
                else:
                    calls += 1
                    print(f"  [tool {calls}] {block.name} {json.dumps(block.input)}",
                          file=sys.stderr, flush=True)
                    text, is_error = await call_mcp_tool(self.session, block.name, block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": text, "is_error": is_error})
            self.messages.append({"role": "user", "content": results})


async def run(args):
    api = client()
    server = StdioServerParameters(command=sys.executable,
                                   args=[str(SERVER), "--profile", str(args.profile)])
    SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
    with SERVER_LOG.open("a", encoding="utf-8") as errlog:
        async with stdio_client(server, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = [mcp_to_claude_tool(t) for t in (await session.list_tools()).tools]
                bot = Assistant(session, tools, api)

                async def answer(q):
                    try:
                        print("\n" + await bot.ask(q) + "\n", flush=True)
                    except RuntimeError as e:
                        print(f"\n{e}\n", flush=True)
                        bot.messages.clear()  # start fresh after an API error

                if args.ask:
                    await answer(args.ask)
                else:
                    print("DHS forecast assistant. Ask about opportunities, fit, or changes. "
                          "Type 'quit' to exit, 'new' to start a new conversation.\n")
                    while True:
                        try:
                            q = (await asyncio.to_thread(input, "you> ")).strip()
                        except (EOFError, KeyboardInterrupt):
                            print()
                            break
                        if not q:
                            continue
                        if q.lower() in ("quit", "exit", "q"):
                            break
                        if q.lower() == "new":
                            bot.messages.clear()
                            print("Started a new conversation.\n")
                            continue
                        await answer(q)
                t = bot.tokens
                print(f"[tokens] {t['input']} input + {t['cache_write']} written to cache + "
                      f"{t['cache_read']} read from cache, "
                      f"{t['output']} output", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Ask questions about the DHS APFS forecast.")
    parser.add_argument("--ask", help="ask one question and exit")
    parser.add_argument("--profile", default=str(HERE / "profile.json"),
                        help="company profile JSON (default: profile.json)")
    args = parser.parse_args()
    if not Path(args.profile).exists():
        sys.exit(f"Profile not found: {args.profile}")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
