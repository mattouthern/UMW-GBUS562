"""DHS forecast assistant as a web app.

A thin FastAPI layer over assistant.py: the same Claude model, MCP tools, APFS Number check,
reports, saved searches and run log. The page (web.html) never sees the API key; it stays
on the server, read from the API_KEY environment variable (a Codespaces secret).

Usage (from the top of the repository):
    .venv/bin/python capstone/web.py                 # then open port 8000 from the Ports tab
    .venv/bin/python capstone/web.py --port 8001 --profile my_company.json

The server listens on 127.0.0.1 only. In Codespaces, keep the forwarded port Private: the
page has no login of its own, and every question is charged to the API key.

It is built for one user: there is one conversation, and questions are answered one at a time.
"""

import argparse
import asyncio
import json
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.append(str(HERE))
import assistant  # noqa: E402
import forecast_db  # noqa: E402

PAGE = HERE / "web.html"
MAX_QUESTION = 2000  # characters


class State:
    """Everything one running server keeps between requests."""
    profile = HERE / "profile.json"
    bot = None
    lock = None
    last_question = None
    last_good = None  # (question, answer, search name) of the last answer worth exporting


state = State()


@asynccontextmanager
async def lifespan(app):
    """Start the way assistant.py does: load new downloads, then open one MCP session."""
    api = assistant.client()
    assistant.load_new_downloads()
    server = StdioServerParameters(command=sys.executable,
                                   args=[str(assistant.SERVER), "--profile", str(state.profile)])
    assistant.SERVER_LOG.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncExitStack() as stack:
        errlog = stack.enter_context(assistant.SERVER_LOG.open("a", encoding="utf-8"))
        read, write = await stack.enter_async_context(stdio_client(server, errlog=errlog))
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        tools = [assistant.mcp_to_claude_tool(t) for t in (await session.list_tools()).tools]
        state.bot = assistant.Assistant(session, tools, api)
        state.lock = asyncio.Lock()
        print("[web] Ready.", file=sys.stderr, flush=True)
        yield
        t = state.bot.tokens
        print(f"[tokens] {t['input']} input + {t['cache_write']} written to cache + "
              f"{t['cache_read']} read from cache, {t['output']} output", file=sys.stderr)


app = FastAPI(title="DHS Forecast Assistant", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)


class AskBody(BaseModel):
    question: str | None = None
    search: str | None = None


class SaveBody(BaseModel):
    name: str


@app.get("/")
def page():
    return FileResponse(PAGE, media_type="text/html")


@app.get("/api/status")
def status():
    profile = json.loads(Path(state.profile).read_text(encoding="utf-8"))
    snaps = forecast_db.status()["snapshots"]
    latest = snaps[-1] if snaps else None
    return {
        "company": profile.get("company", ""),
        "model": assistant.MODEL,
        "forecast_file": latest["file_name"] if latest else None,
        "forecast_published": latest["latest_published"] if latest else None,
        "downloads_loaded": len(snaps),
    }


@app.get("/api/searches")
def searches():
    return [{"name": n, "question": q} for n, q in assistant.read_searches().items()]


@app.post("/api/ask")
async def ask(body: AskBody):
    name = None
    if body.search:
        saved = assistant.read_searches()
        if body.search not in saved:
            raise HTTPException(404, f"No saved search named '{body.search}'.")
        name, question = body.search, saved[body.search]
    else:
        question = (body.question or "").strip()
    if not question:
        raise HTTPException(400, "Type a question or pick a saved search.")
    if len(question) > MAX_QUESTION:
        raise HTTPException(400, f"Questions are limited to {MAX_QUESTION} characters.")
    if state.lock.locked():
        raise HTTPException(409, "Still working on the last question. Please wait.")
    async with state.lock:
        answer, ok = await assistant.handle(state.bot, question)
    state.last_question = question
    if ok:
        state.last_good = (question, answer, name)
    return {"question": question, "search": name, "answer": answer, "ok": ok}


@app.post("/api/searches")
def save(body: SaveBody):
    if not state.last_question:
        raise HTTPException(400, "Ask a question first, then save it.")
    name = body.name.strip().lower()
    replaced = name in assistant.read_searches()
    try:
        assistant.save_search(name, state.last_question)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"name": name, "question": state.last_question, "replaced": replaced}


@app.post("/api/export")
def export():
    if not state.last_good:
        raise HTTPException(400, "There's no answer to export yet.")
    path = assistant.write_report(*state.last_good, state.profile)
    return {"file": str(path.relative_to(HERE.parent)), "name": path.name,
            "markdown": path.read_text(encoding="utf-8")}


@app.post("/api/new")
async def new():
    if state.lock.locked():
        raise HTTPException(409, "Still working on the last question. Please wait.")
    state.bot.messages.clear()
    state.last_question = None
    state.last_good = None
    return {"ok": True}


def main():
    parser = argparse.ArgumentParser(description="Run the DHS forecast assistant as a web app.")
    parser.add_argument("--port", type=int, default=8000, help="port to listen on (default 8000)")
    parser.add_argument("--profile", default=str(HERE / "profile.json"),
                        help="company profile JSON (default: profile.json)")
    args = parser.parse_args()
    if not os.environ.get("API_KEY"):
        sys.exit("API_KEY is not set. Add it as a Codespaces secret and restart the codespace.")
    if not Path(args.profile).exists():
        sys.exit(f"Profile not found: {args.profile}")
    state.profile = Path(args.profile)
    print(f"[web] Starting on http://127.0.0.1:{args.port} . In Codespaces, open it from the "
          "Ports tab and keep the port Private.", file=sys.stderr, flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
