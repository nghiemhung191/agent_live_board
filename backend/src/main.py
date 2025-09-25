from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from datetime import datetime
from typing import Optional
import os
from pathlib import Path
import subprocess
import shutil
import shlex
import re
import asyncio
import json
from pydantic import BaseModel
from .reader import (
    read_current_entries,
    DEFAULT_LOG_DIR,
    scan_sessions,
    session_flows,
    session_events,
    session_contents,
    session_fsm,
    session_fsm_page,
    session_turn_count,
    session_turn_fsm,
    session_cwd,
    session_first_user_prompt,
    history_index_for_session,
    history_sessions_ordered,
)


app = FastAPI(title="Codex Session Dashboard")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    ASSETS_DIR = STATIC_DIR / "assets"
    if ASSETS_DIR.exists():
        app.mount("/assets", StaticFiles(directory=str(ASSETS_DIR)), name="assets")


@app.get("/")
def index():
    index_path = STATIC_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return JSONResponse({"status": "ok", "message": "Dashboard backend is running."})


@app.get("/api/current")
def api_current(date: Optional[str] = Query(default=None, description="YYYY-MM-DD or empty for today")):
    day = None
    if date:
        try:
            day = datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            day = None
    entries = read_current_entries(DEFAULT_LOG_DIR, date=day)
    return [
        {"session_id": e.session_id, "flow_id": e.flow_id, "text": e.text, "timestamp": e.timestamp.isoformat()}
        for e in entries
    ]


@app.get("/api/sessions")
def api_sessions(scope: Optional[str] = Query(default="all"), date: Optional[str] = Query(default=None)):
    # If scope=='today', filter to today's directory only (compat path via read_current_entries)
    if scope == "today":
        day = None
        if date:
            try:
                day = datetime.strptime(date, "%Y-%m-%d")
            except ValueError:
                day = None
        entries = read_current_entries(DEFAULT_LOG_DIR, date=day)
        # derive unique sessions with minimal info
        uniq: dict[str, dict] = {}
        for e in entries:
            d = day.date().isoformat() if day else datetime.now().date().isoformat()
            meta = uniq.setdefault(
                e.session_id,
                {"session_id": e.session_id, "fullname": e.session_id, "date": d, "tokens_total": 0, "last_event_id": -1},
            )
            try:
                ev_id = int(e.flow_id)
            except (TypeError, ValueError):
                ev_id = -1
            if ev_id > meta.get("last_event_id", -1):
                meta["last_event_id"] = ev_id
        return list(uniq.values())
    # default: scan all sessions and then order by Codex history recency
    scanned = {s.session_id: s for s in scan_sessions(DEFAULT_LOG_DIR)}
    order = history_sessions_ordered()
    out = []
    seen = set()
    for idx, sid in enumerate(order):
        seen.add(sid)
        s = scanned.get(sid)
        if s:
            item = {
                "session_id": s.session_id,
                "fullname": s.fullname,
                "date": s.date,
                "tokens_total": s.tokens_total,
                "index": idx,
                "first_user_input": s.first_prompt,
                "last_event_id": getattr(s, 'last_event_id', -1),
            }
            if getattr(s, 'last_ts', None):
                item["last_ts"] = s.last_ts.isoformat()
        else:
            item = {
                "session_id": sid,
                "fullname": sid,
                "date": "unknown",
                "tokens_total": 0,
                "index": idx,
                "first_user_input": "",
                "last_event_id": -1,
            }
        out.append(item)
    # Append any sessions not present in history at the end
    for sid, s in scanned.items():
        if sid in seen:
            continue
        item = {
            "session_id": s.session_id,
            "fullname": s.fullname,
            "date": s.date,
            "tokens_total": s.tokens_total,
            "first_user_input": getattr(s, 'first_prompt', ''),
            "last_event_id": getattr(s, 'last_event_id', -1),
        }
        if getattr(s, 'last_ts', None):
            item["last_ts"] = s.last_ts.isoformat()
        out.append(item)
    return out


@app.get("/api/flows")
def api_flows(session_id: str, unique: bool = Query(default=True), date: Optional[str] = Query(default=None)):
    # unique=True returns individual events; unique=False returns aggregated-by-type summary
    if unique:
        return session_events(DEFAULT_LOG_DIR, session_id)
    flows = session_flows(DEFAULT_LOG_DIR, session_id)
    for f in flows:
        f["id"] = f.pop("index", None)
    return flows


@app.get("/api/contents")
def api_contents(session_id: str, flow_type: Optional[str] = None, flow_id: Optional[int] = None):
    # If flow_id provided, return a single event by that index
    if flow_id is not None:
        events = session_events(DEFAULT_LOG_DIR, session_id)
        for ev in events:
            if ev.get("id") == flow_id:
                return [{"timestamp": ev.get("timestamp"), "text": ev.get("text", ""), "type": ev.get("type")}] 
        return []
    # Backward compatibility: return all contents for a given flow type
    if flow_type:
        return session_contents(DEFAULT_LOG_DIR, session_id, flow_type)
    return []


@app.get("/api/fsm")
def api_fsm(
    session_id: str,
    last_turns: Optional[int] = Query(default=3, description="Number of latest user_message turns"),
    max_events: Optional[int] = Query(default=200, description="Global cap on nodes in diagram"),
    per_turn: Optional[int] = Query(default=300, description="Max events per turn"),
):
    return {"mermaid": session_fsm(DEFAULT_LOG_DIR, session_id, last_turns=last_turns, max_events=max_events, per_turn=per_turn)}


@app.get("/api/fsm_meta")
def api_fsm_meta(session_id: str):
    return {"total_turns": session_turn_count(DEFAULT_LOG_DIR, session_id)}


@app.get("/api/fsm_page")
def api_fsm_page(session_id: str, page: int = Query(0, ge=0), turns_per_page: int = Query(8, gt=0), per_turn: int = Query(300, gt=0)):
    return {"mermaid": session_fsm_page(DEFAULT_LOG_DIR, session_id, page=page, turns_per_page=turns_per_page, per_turn=per_turn)}


@app.get("/api/turn_page")
def api_turn_page(session_id: str, turn: int = Query(1, ge=1), per_turn: int = Query(300, gt=1)):
    total = session_turn_count(DEFAULT_LOG_DIR, session_id)
    return {"mermaid": session_turn_fsm(DEFAULT_LOG_DIR, session_id, turn_index=turn, per_turn=per_turn), "turn": turn, "total_turns": total}


class ResumeRequest(BaseModel):
    session_id: str


@app.post("/api/resume")
def api_resume(req: ResumeRequest):
    session_id = (req.session_id or "").strip()
    if not session_id:
        raise HTTPException(status_code=400, detail="session_id is required")

    cmd = os.environ.get("CODEX_CLI_CMD", "codex")
    if not shutil.which(cmd):
        raise HTTPException(status_code=400, detail=f"CLI '{cmd}' not found in PATH; set CODEX_CLI_CMD env var")

    tmux_session = os.environ.get("DASHBOARD_TMUX_SESSION", "multi-agent-dashboard")
    # Ensure tmux session exists (fallback path)
    has = subprocess.run(["tmux", "has-session", "-t", tmux_session], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if has.returncode != 0:
        subprocess.run(["tmux", "new-session", "-d", "-s", tmux_session, "-n", "server"], check=False)

    # Determine best working directory from session metadata
    cwd = session_cwd(DEFAULT_LOG_DIR, session_id) or str(Path(__file__).resolve().parents[2])
    # Ensure trust level for this project
    trust = os.environ.get("CODEX_TRUST_LEVEL", "trusted")  # 'trusted' avoids interactive prompt
    try:
        _ensure_codex_trust(cwd, trust)
    except Exception:
        pass

    # Push a fresh entry to history so this session appears at (near) the top of Codex's resume list
    prompt_snippet = session_first_user_prompt(DEFAULT_LOG_DIR, session_id) or f"Resume {session_id}"
    _ensure_history_entry(session_id, prompt_snippet)
    # Determine index in history-ordered list; default to 0 (top)
    try:
        index = history_index_for_session(session_id)
    except Exception:
        index = 0
    if index is None:
        index = 0
    # Open resume with no query; then arrow-down into list and press Enter
    osa_cmd = [
        "osascript", "-e",
        f'tell application "Terminal" to do script "cd {shlex.quote(cwd)}; {shlex.quote(cmd)} --resume"'
    ]
    osa_act = ["osascript", "-e", 'tell application "Terminal" to activate']
    osa_ok = subprocess.run(osa_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if osa_ok.returncode == 0:
        subprocess.run(osa_act, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Interact with the picker: either arrow down to the correct index, or just Enter for query mode
        try:
            import time as _t
            _t.sleep(1.2)
            # Move focus to the list and down to the desired entry: send Down Arrow index+1 times, then Enter
            for _ in range(int(index) + 1):
                subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 125'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                _t.sleep(0.05)
            subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 36'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
        return {"status": "started", "terminal": "Terminal", "cwd": cwd, "command": f"codex --resume (index {index})"}

    # Fallback to tmux window if Terminal is unavailable
    short = session_id.split("-")[0]
    window_name = f"resume-{short}"
    run_cmd = f"cd {shlex.quote(cwd)} && {shlex.quote(cmd)} --resume"
    subprocess.run(["tmux", "new-window", "-t", tmux_session, "-n", window_name, run_cmd], check=False)
    return {"status": "started", "window": f"{tmux_session}:{window_name}", "cwd": cwd, "command": run_cmd}


def _ensure_history_entry(session_id: str, text: str) -> None:
    """Append a fresh history entry so the resume list shows this session first."""
    hist = Path.home() / ".codex" / "history.jsonl"
    hist.parent.mkdir(parents=True, exist_ok=True)
    try:
        import json, time
        entry = {"session_id": session_id, "ts": int(time.time()), "text": " ".join((text or "").split())}
        with hist.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _ensure_codex_trust(cwd: str, level: str) -> None:
    """Ensure ~/.codex/config.toml has a single projects."cwd" section with trust_level set.
    Removes any duplicate sections for this cwd before writing.
    """
    conf_dir = Path.home() / ".codex"
    conf_dir.mkdir(parents=True, exist_ok=True)
    conf = conf_dir / "config.toml"
    key_header = f'[projects."{cwd}"]'
    trust_line = f'trust_level = "{level}"'

    if not conf.exists():
        conf.write_text(f"{key_header}\n{trust_line}\n", encoding="utf-8")
        return

    text = conf.read_text(encoding="utf-8")
    # Remove all existing occurrences of this section (header to before next '[' line)
    pattern = re.compile(rf"^\[projects\.\"{re.escape(cwd)}\"\]\s*$", re.MULTILINE)
    while True:
        m = pattern.search(text)
        if not m:
            break
        start = m.start()
        # find next header start
        m2 = re.search(r"^\[", text[m.end():], re.MULTILINE)
        end = m.end() + (m2.start() if m2 else len(text) - m.end())
        text = text[:start] + text[end:]

    # Append a single clean section at the end
    text = text.rstrip() + "\n" + key_header + "\n" + trust_line + "\n"
    conf.write_text(text, encoding="utf-8")
@app.get("/api/flows_stream")
async def api_flows_stream(request: Request, session_id: str):
    async def event_generator():
        last_events = None
        while True:
            if await request.is_disconnected():
                break
            events = session_events(DEFAULT_LOG_DIR, session_id)
            if last_events is None or events != last_events:
                payload = json.dumps({"type": "snapshot", "events": events}, ensure_ascii=False)
                yield f"data: {payload}\n\n"
                last_events = events
            await asyncio.sleep(0.2)

    response = StreamingResponse(event_generator(), media_type="text/event-stream")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Connection"] = "keep-alive"
    return response
