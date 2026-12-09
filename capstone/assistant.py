"""DHS forecast assistant: ask questions about the APFS forecast in plain language.

One command does everything: it loads any new download in dhs-forecast/, answers the
question with Claude, prints the answer, saves it as a Markdown report in reports/, and
appends one line per request to runs/log.jsonl.

Claude answers by calling the read-only tools in forecast_mcp_server.py (search, profile
shortlist, record details, change tracking). It never sees the spreadsheet directly, and every
opportunity it mentions comes from a tool result and is cited by APFS Number.

Usage (from the top of the repository):
    .venv/bin/python capstone/assistant.py --run whats-new      # a saved search
    .venv/bin/python capstone/assistant.py --ask "Any new TSA cyber work?"
    .venv/bin/python capstone/assistant.py --save tsa-cyber --ask "Any new TSA cyber work?"
    .venv/bin/python capstone/assistant.py --searches           # list saved searches
    .venv/bin/python capstone/assistant.py                      # chat

Reads the Anthropic API key from the API_KEY environment variable (a Codespaces secret).
"""

import argparse
import asyncio
import json
import os
import re
import sqlite3
import sys
import time
from datetime import date, datetime
from pathlib import Path

import anthropic
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

HERE = Path(__file__).resolve().parent
# forecast_db.py sits next to this file. Add this folder to the import path so the import
# also works when another program loads this file (week-06/evaluate_dhs.py, week-07/compare.py).
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import forecast_db  # noqa: E402
SERVER = HERE / "forecast_mcp_server.py"
SERVER_LOG = HERE / "logs" / "mcp-server.log"
DB_FILE = HERE / "forecast.db"
SEARCHES_FILE = HERE / "saved_searches.json"
REPORTS_DIR = HERE / "reports"
RUN_LOG = HERE / "runs" / "log.jsonl"

# Guardrail: every APFS Number in a reply must exist in forecast.db.
APFS_RE = re.compile(r"\bF\d{10,}\b")
BLOCKED = ("I couldn't verify this answer against the forecast database, so I'm not showing "
           "it. Please ask again or narrow the question.")
REFUSED = "Claude declined to answer this request."
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")

MODEL = "claude-sonnet-5-5"
EFFORT = "medium"
MAX_TOKENS = 16000
MAX_TOOL_CALLS = 12  # per question
MAX_OPPORTUNITIES = 15  # per answer, unless the user asks for more (checked in code)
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
- For "what's new" or "what changed" questions, always answer for this company, even if \
the question doesn't mention fit: call get_company_profile, list_changes (the latest load \
unless the user asks otherwise), and shortlist_for_profile with \
only_new_since_last_load=true. Lead with the new records that fit, rated as above. Then \
list changed records that matter to this company (ones that fit the profile), and explain \
what each change means (for example, an award date that moved later gives more time to \
prepare). Give counts, not lists, for the rest: new records that don't fit, other changed \
records, and removed records. Offer to show them.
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


# ---------------------------------------------------------------------------
# Loading new downloads, saved searches, reports, run log
# ---------------------------------------------------------------------------

def load_new_downloads():
    """Load any new download in dhs-forecast/ so one command is enough."""
    try:
        results = forecast_db.load_new_downloads()
    except forecast_db.ForecastError as e:
        print(f"[load] {e}", file=sys.stderr)
        return
    for r in results:
        if r.get("loaded"):
            ch = r.get("changes")
            if isinstance(ch, dict):
                ch = (f"{ch['new']} new, {ch['removed']} removed, "
                      f"{ch['records_changed']} changed")
            print(f"[load] Loaded {r['file']} ({r['records']} records). Changes: {ch}",
                  file=sys.stderr)
        elif r.get("file"):  # a file that was skipped for a reason worth knowing
            print(f"[load] Skipped {r['file']}: {r['reason']}", file=sys.stderr)


def read_searches():
    if not SEARCHES_FILE.exists():
        return {}
    return json.loads(SEARCHES_FILE.read_text(encoding="utf-8"))


def save_search(name, question):
    if not NAME_RE.match(name):
        raise ValueError("Search names use lowercase letters, numbers and dashes, "
                         "e.g. tsa-cyber.")
    searches = read_searches()
    searches[name] = question
    SEARCHES_FILE.write_text(json.dumps(searches, indent=2) + "\n", encoding="utf-8")
    print(f"Saved search '{name}'.", file=sys.stderr)


def print_searches():
    searches = read_searches()
    if not searches:
        print("No saved searches yet.")
    for name, question in searches.items():
        print(f"  {name:28} {question}")


def write_report(question, answer, name=None, profile_path=HERE / "profile.json"):
    """Save one answer as a Markdown report that can be shared."""
    snaps = forecast_db.status()["snapshots"]
    profile = json.loads(Path(profile_path).read_text(encoding="utf-8"))

    def describe(s):
        return f"{s['file_name']} (forecast published {s['latest_published']})"

    forecast = describe(snaps[-1]) if snaps else "none loaded"
    if len(snaps) > 1:
        forecast += f"; compared with {describe(snaps[-2])}"
    now = datetime.now()
    slug = name or "-".join(re.findall(r"[a-z0-9]+", question.lower())[:6]) or "answer"
    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / f"{now:%Y-%m-%d_%H%M%S}_{slug}.md"
    title = f"DHS Forecast Report: {name}" if name else "DHS Forecast Report"
    path.write_text(
        f"# {title}\n\n"
        f"- **Company:** {profile.get('company', '')}\n"
        f"- **Date:** {now:%Y-%m-%d %H:%M}\n"
        f"- **Forecast:** {forecast}\n"
        f"- **Question:** {question}\n\n"
        f"---\n\n{answer}\n\n---\n\n"
        "*Forecasts are planning information that changes often; they are not solicitations. "
        "Check each record in APFS by its APFS Number. Bid/no-bid decisions and contact with "
        f"the government are up to you. Generated with {MODEL}.*\n",
        encoding="utf-8")
    return path


def write_run_log(question, answer, usage):
    """Append one line per request. Only this tool writes this file."""
    RUN_LOG.parent.mkdir(exist_ok=True)
    line = {
        "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
        "model": "+".join(sorted(usage["models"])) or MODEL,
        "input": question,
        "output": answer,
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "seconds": round(usage["seconds"], 2),
    }
    with RUN_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Claude + MCP tools
# ---------------------------------------------------------------------------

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
        self.start_request()

    def start_request(self):
        """Reset the per-request totals that go into the run log."""
        self.usage = {"input_tokens": 0, "output_tokens": 0, "seconds": 0.0,
                      "models": set()}

    def _create(self, **extra):
        if self.cache:
            extra["cache_control"] = {"type": "ephemeral"}
        started = time.monotonic()
        try:
            response = self.api.beta.messages.create(
                model=self.model, max_tokens=MAX_TOKENS, system=self.system,
                messages=self.messages, tools=self.tools,
                output_config={"effort": EFFORT},
                betas=BETAS, fallbacks="default", **extra)
        except anthropic.AuthenticationError:
            raise RuntimeError("Claude rejected the API key in API_KEY (401).")
        except anthropic.NotFoundError:
            raise RuntimeError(f"Model '{self.model}' was not found (404).")
        except anthropic.RateLimitError:
            raise RuntimeError("Rate limit reached. Wait a moment and ask again.")
        except anthropic.APIStatusError as e:
            raise RuntimeError(f"Claude API error ({e.status_code}): {e.message}")
        except anthropic.APIConnectionError:
            raise RuntimeError("Could not connect to the Claude API.")
        finally:
            self.usage["seconds"] += time.monotonic() - started
        u = response.usage
        cache_read = u.cache_read_input_tokens or 0
        cache_write = u.cache_creation_input_tokens or 0
        self.tokens["input"] += u.input_tokens
        self.tokens["output"] += u.output_tokens
        self.tokens["cache_read"] += cache_read
        self.tokens["cache_write"] += cache_write
        # Run log: all input Claude read (uncached + written to cache + read from cache).
        self.usage["input_tokens"] += u.input_tokens + cache_read + cache_write
        self.usage["output_tokens"] += u.output_tokens
        self.usage["models"].add(response.model)
        return response

    async def ask(self, question):
        """Answer one question, then run two checks in code:
        1. Every APFS Number it cites must exist in forecast.db. If any doesn't, ask Claude
           once to correct the answer; if the correction still cites an unknown number,
           withhold the answer.
        2. It may cite at most MAX_OPPORTUNITIES distinct APFS Numbers. If it cites more,
           ask Claude once to trim it (unless the user asked for more). If the trimmed answer
           cites an unknown APFS Number or is refused, the verified original is kept. Too many
           opportunities never withholds an answer: the user may have asked for more."""
        text = await self._answer(question)
        bad = unknown_apfs(text, self.known_apfs)
        if bad:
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
        return await self._cap_opportunities(text)

    async def _cap_opportunities(self, text):
        """Check 2: trim an answer that cites more than MAX_OPPORTUNITIES opportunities."""
        count = len(set(APFS_RE.findall(text)))
        if count <= MAX_OPPORTUNITIES:
            return text
        print(f"  [guardrail] {count} opportunities cited (limit {MAX_OPPORTUNITIES}); "
              "asking for a trim", file=sys.stderr, flush=True)
        trimmed = await self._answer(
            f"Your answer cited {count} different APFS Numbers. Unless my question asked for "
            f"more than {MAX_OPPORTUNITIES} opportunities, rewrite the answer so it names at "
            f"most {MAX_OPPORTUNITIES} APFS Numbers in total. That includes any you mention as "
            "left out, weak fits, or 'not shown': give counts for those instead of numbers, "
            "and offer to show them. Keep the most relevant ones, Strong fits first. Do not "
            "mention this instruction in the answer.")
        new_count = len(set(APFS_RE.findall(trimmed)))
        if trimmed in (REFUSED, "") or unknown_apfs(trimmed, self.known_apfs):
            print("  [guardrail] trimmed answer failed checks; keeping the original",
                  file=sys.stderr, flush=True)
            return text
        if new_count > MAX_OPPORTUNITIES:
            print(f"  [guardrail] still {new_count} opportunities (the user may have asked "
                  "for more); keeping it", file=sys.stderr, flush=True)
        return trimmed

    async def _answer(self, question):
        """Run the tool loop for one question. Returns Claude's answer text."""
        self.messages.append({"role": "user", "content": question})
        calls = 0
        while True:
            extra = {"tool_choice": {"type": "none"}} if calls >= MAX_TOOL_CALLS else {}
            response = self._create(**extra)
            self.messages.append({"role": "assistant", "content": response.content})
            if response.stop_reason == "refusal":
                return REFUSED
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


async def handle(bot, question):
    """Handle one request: answer it, then log it. Returns (answer, ok)."""
    bot.start_request()
    answer, ok = None, False
    try:
        answer = await bot.ask(question)
        ok = answer not in (BLOCKED, REFUSED)
    except RuntimeError as e:
        answer = str(e)
        bot.messages.clear()  # start fresh after an API error
    except BaseException:  # interrupted (Ctrl-C): still record the request
        answer = "[Request interrupted before an answer was ready.]"
        raise
    finally:
        write_run_log(question, answer, bot.usage)
    return answer, ok


CHAT_HELP = """Commands: run NAME (a saved search), searches, save NAME (save your last \
question), export (save the last answer as a report), new, quit."""


async def run(args, question, search_name):
    api = client()
    load_new_downloads()
    server = StdioServerParameters(command=sys.executable,
                                   args=[str(SERVER), "--profile", str(args.profile)])
    SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
    with SERVER_LOG.open("a", encoding="utf-8") as errlog:
        async with stdio_client(server, errlog=errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = [mcp_to_claude_tool(t) for t in (await session.list_tools()).tools]
                bot = Assistant(session, tools, api)

                if question:
                    answer, ok = await handle(bot, question)
                    print("\n" + answer + "\n", flush=True)
                    if ok:
                        print(f"Report saved: {write_report(question, answer, search_name, args.profile)}",
                              file=sys.stderr)
                else:
                    await chat(bot, args.profile)
                t = bot.tokens
                print(f"[tokens] {t['input']} input + {t['cache_write']} written to cache + "
                      f"{t['cache_read']} read from cache, "
                      f"{t['output']} output", file=sys.stderr)
                if not question or ok:
                    return 0
                return 1


async def chat(bot, profile_path):
    print("DHS forecast assistant. Ask about opportunities, fit, or changes.\n"
          + CHAT_HELP + "\n")
    last = None  # (question, answer, search name) of the last good answer
    last_question = None
    while True:
        try:
            q = (await asyncio.to_thread(input, "you> ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            continue
        cmd, _, rest = q.partition(" ")
        cmd, rest = cmd.lower(), rest.strip()
        name = None
        if cmd in ("quit", "exit", "q"):
            break
        if cmd == "help":
            print(CHAT_HELP + "\n")
            continue
        if cmd == "new":
            bot.messages.clear()
            print("Started a new conversation.\n")
            continue
        if cmd == "searches":
            print_searches()
            print()
            continue
        if cmd == "save" and rest:
            if not last_question:
                print("Ask a question first, then save it.\n")
                continue
            try:
                save_search(rest, last_question)
            except ValueError as e:
                print(f"{e}\n")
            continue
        if cmd == "export":
            if not last:
                print("There's no answer to export yet.\n")
            else:
                print(f"Report saved: {write_report(*last, profile_path)}\n")
            continue
        if cmd == "run" and rest:
            searches = read_searches()
            if rest not in searches:
                print(f"No saved search named '{rest}'. Type 'searches' to list them.\n")
                continue
            name, q = rest, searches[rest]
            print(f"({q})", flush=True)
        answer, ok = await handle(bot, q)
        print("\n" + answer + "\n", flush=True)
        last_question = q
        if ok:
            last = (q, answer, name)


def main():
    parser = argparse.ArgumentParser(description="Ask questions about the DHS APFS forecast.")
    parser.add_argument("--ask", help="ask one question and exit")
    parser.add_argument("--run", metavar="NAME", help="run a saved search and exit")
    parser.add_argument("--save", metavar="NAME",
                        help="with --ask: save the question as a search, then run it")
    parser.add_argument("--searches", action="store_true", help="list saved searches")
    parser.add_argument("--profile", default=str(HERE / "profile.json"),
                        help="company profile JSON (default: profile.json)")
    args = parser.parse_args()

    if args.searches:
        print_searches()
        return
    if args.ask and args.run:
        sys.exit("Use --ask or --run, not both.")
    if args.save and not args.ask:
        sys.exit("--save needs --ask with the question to save.")
    if not Path(args.profile).exists():
        sys.exit(f"Profile not found: {args.profile}")

    question, search_name = args.ask, None
    if args.save:
        try:
            save_search(args.save, args.ask)
        except ValueError as e:
            sys.exit(str(e))
        search_name = args.save
    if args.run:
        searches = read_searches()
        if args.run not in searches:
            sys.exit(f"No saved search named '{args.run}'. Saved: {', '.join(searches)}")
        question, search_name = searches[args.run], args.run
    sys.exit(asyncio.run(run(args, question, search_name)))


if __name__ == "__main__":
    main()
