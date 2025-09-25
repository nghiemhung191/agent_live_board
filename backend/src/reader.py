import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Dict, Iterable, List, Optional, Tuple


def _default_sse_dir() -> Path:
    env = os.environ.get("CODEX_SSE_DIR") or os.environ.get("CODEX_LOG_DIR")
    if env:
        p = Path(env).expanduser()
        if p.exists():
            return p
    # fallbacks that match the mitmproxy stream_watch layout
    candidates = [
        Path("/d/data/stream_watch/output/codex"),
        Path.home() / "quantum-trading-system" / "agent-executors" / "stream_watch" / "output" / "codex",
        Path.home() / "stream_watch" / "output" / "codex",
    ]
    for c in candidates:
        if c.exists():
            return c
    return Path.home() / ".codex" / "sse"


DEFAULT_LOG_DIR = str(_default_sse_dir())
HISTORY_PATH = Path(os.path.expanduser("~/.codex/history.jsonl"))


@dataclass
class Entry:
    timestamp: datetime
    session_id: str
    flow_id: str
    text: str


@dataclass
class SessionSummary:
    session_id: str
    fullname: str
    date: str
    tokens_total: int
    path: Path
    last_ts: Optional[datetime] = None
    first_prompt: str = ""
    last_event_id: int = -1


@dataclass
class FlowEvent:
    id: int
    flow_id: str
    type: str
    timestamp: datetime
    text: str


@dataclass
class SessionData:
    session_id: str
    fullname: str
    date: Optional[str] = None
    tokens_total: int = 0
    events: List[FlowEvent] = field(default_factory=list)
    flow_events: Dict[str, List[int]] = field(default_factory=dict)
    flow_order: List[str] = field(default_factory=list)
    last_ts: Optional[datetime] = None
    start_ts: Optional[datetime] = None
    history_index: int = 0


@dataclass
class FlowMeta:
    flow_id: str
    session: SessionData
    start_ts: Optional[datetime] = None
    last_ts: Optional[datetime] = None
    has_user_prompt: bool = False
    buffers: Dict[str, str] = field(default_factory=dict)
    user_event_id: Optional[int] = None
    event_ids: Dict[str, int] = field(default_factory=dict)


_LINE_RE = re.compile(r"^(?P<ts>\S+)\s+flow=(?P<flow>[0-9a-f\-]+)\s+(?P<body>.*)$")
_TOOL_ARGS_KEYS = ["session_id", "conversation_id", "x-session-id", "x-client-trace-id", "x-request-id", "x-correlation-id"]
_LABELS = {
    "agent_message": "Agent Message",
    "agent_reasoning": "Agent Reasoning",
    "function_call": "Function Call",
    "response_completed": "Response Completed",
    "user_message": "User Message",
}


def _parse_ts(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        try:
            return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f")
        except Exception:
            return datetime.now()


def _format_tool_args(raw: Optional[str]) -> str:
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text:
        return ""
    try:
        parsed = json.loads(text)
        return json.dumps(parsed, ensure_ascii=False, indent=2)
    except Exception:
        return text


def _ts_sort_value(dt: Optional[datetime]) -> float:
    if isinstance(dt, datetime):
        try:
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc).timestamp()
            return dt.timestamp()
        except Exception:
            pass
    return float('-inf')


class SSEDataCache:
    def __init__(self, base_dir: Path):
        self.base_dir = Path(base_dir)
        # Support both old and new naming conventions
        if (self.base_dir / "sse_responses.log").exists():
            self.log_path = self.base_dir / "sse_responses.log"
            self.flows_dir = self.base_dir / "sse_logs"
        else:
            self.log_path = self.base_dir / "codex_sse_responses.log"
            self.flows_dir = self.base_dir / "codex_sse"
        self.sessions: Dict[str, SessionData] = {}
        self._flows: Dict[str, FlowMeta] = {}
        self._lock = Lock()
        self._offset = 0
        self._last_size = 0
        self._last_mtime = 0
        self._history_data: Dict[str, List[Tuple[int, str]]] = {}
        self._history_mtime: float = 0.0
        self._history_updated: bool = False

    # ---------- helpers ----------
    def _reset_locked(self) -> None:
        self.sessions.clear()
        self._flows.clear()
        self._offset = 0
        self._last_size = 0
        self._last_mtime = 0
        self._history_data = {}
        self._history_mtime = 0.0
        self._history_updated = False

    def reset(self) -> None:
        with self._lock:
            self._reset_locked()

    def _load_history_locked(self) -> None:
        if not HISTORY_PATH.exists():
            self._history_data = {}
            self._history_mtime = 0.0
            return

        try:
            stat = HISTORY_PATH.stat()
            if stat.st_mtime <= self._history_mtime:
                return

            data: Dict[str, List[Tuple[int, str]]] = {}
            with HISTORY_PATH.open('r', encoding='utf-8') as fh:
                import json
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    sid = obj.get('session_id')
                    ts = obj.get('ts')
                    text = obj.get('text')
                    if not isinstance(sid, str) or not isinstance(ts, int):
                        continue
                    if not isinstance(text, str):
                        text = ''
                    data.setdefault(sid, []).append((ts, text))
            for entries in data.values():
                entries.sort(key=lambda item: item[0])
            self._history_data = data
            self._history_mtime = stat.st_mtime
            self._history_updated = True
        except Exception:
            # Ignore history load errors; prompts simply unavailable.
            pass

    def _get_flow_header(self, flow_id: str) -> Tuple[str, Optional[datetime]]:
        session_id: Optional[str] = None
        start_ts: Optional[datetime] = None
        header_path = self.flows_dir / flow_id / "headers.json"
        if header_path.exists():
            try:
                data = json.loads(header_path.read_text(encoding="utf-8"))
                t = data.get("t")
                if isinstance(t, str):
                    start_ts = _parse_ts(t)
                req_headers = data.get("request_headers") or {}
                for key in _TOOL_ARGS_KEYS:
                    val = None
                    for k, v in req_headers.items():
                        if isinstance(k, str) and k.lower() == key.lower() and isinstance(v, str):
                            val = v.strip()
                            break
                    if val:
                        session_id = val
                        break
            except Exception:
                session_id = None
        if not session_id:
            session_id = f"sess:{flow_id[:12]}"
        return session_id, start_ts

    def _ensure_flow(self, flow_id: str) -> FlowMeta:
        fm = self._flows.get(flow_id)
        if fm:
            return fm
        session_id, start_ts = self._get_flow_header(flow_id)
        sess = self.sessions.get(session_id)
        if not sess:
            sess = SessionData(session_id=session_id, fullname=session_id)
            if start_ts:
                sess.start_ts = start_ts
                sess.date = start_ts.date().isoformat()
            self.sessions[session_id] = sess
        if flow_id not in sess.flow_events:
            sess.flow_events[flow_id] = []
            sess.flow_order.append(flow_id)
        fm = FlowMeta(flow_id=flow_id, session=sess, start_ts=start_ts)
        self._flows[flow_id] = fm
        self._attach_history_prompt(fm)
        return fm

    def _attach_history_prompt(self, fm: FlowMeta) -> None:
        if fm.user_event_id is not None or fm.has_user_prompt:
            return
        session = fm.session
        prompts = self._history_data.get(session.session_id, []) or []
        if session.history_index >= len(prompts):
            return
        ts = fm.start_ts or datetime.now()
        raw_ts, raw_text = prompts[session.history_index]
        try:
            ts = datetime.fromtimestamp(raw_ts)
        except Exception:
            ts = fm.start_ts or datetime.now()
        text = raw_text or ''
        event_id = self._add_event(fm, 'user_message', text, ts)
        fm.user_event_id = event_id
        fm.has_user_prompt = True
        session.history_index += 1

    def _ensure_user_event(self, fm: FlowMeta) -> FlowEvent:
        if fm.user_event_id is None:
            self._attach_history_prompt(fm)
        session = fm.session
        if fm.user_event_id is None or fm.user_event_id >= len(session.events):
            ts = fm.start_ts or datetime.now()
            fm.user_event_id = self._add_event(fm, 'user_message', '', ts)
        return session.events[fm.user_event_id]

    def _sync_history_for_session(self, session: SessionData) -> None:
        prompts = self._history_data.get(session.session_id)
        if not prompts:
            return

        ordered_flows = [self._flows.get(fid) for fid in session.flow_order]
        ordered_flows = [fm for fm in ordered_flows if fm is not None]

        candidates: List[Tuple[FlowMeta, Optional[FlowEvent]]] = []
        for fm in ordered_flows:
            ev: Optional[FlowEvent] = None
            if fm.user_event_id is not None and fm.user_event_id < len(session.events):
                ev = session.events[fm.user_event_id]
                if isinstance(ev.text, str) and ev.text.strip():
                    continue
            candidates.append((fm, ev))

        idx = session.history_index
        total_prompts = len(prompts)
        while idx < total_prompts and candidates:
            ts_raw, text = prompts[idx]
            fm, ev = candidates.pop(0)
            if not isinstance(text, str):
                text = ''
            try:
                ts = datetime.fromtimestamp(ts_raw)
            except Exception:
                base_ts = ev.timestamp if ev else fm.start_ts
                ts = base_ts or datetime.now()
            if ev is None:
                event_id = self._add_event(fm, 'user_message', text, ts)
                fm.user_event_id = event_id
                fm.has_user_prompt = True
                ev = session.events[event_id]
            else:
                ev.text = text
                ev.timestamp = ts
                fm.has_user_prompt = True
            if fm.last_ts is None or _ts_sort_value(ts) > _ts_sort_value(fm.last_ts):
                fm.last_ts = ts
            if fm.start_ts is None or _ts_sort_value(ts) < _ts_sort_value(fm.start_ts):
                fm.start_ts = ts
            if session.start_ts is None or _ts_sort_value(ts) < _ts_sort_value(session.start_ts):
                session.start_ts = ts
            if session.last_ts is None or _ts_sort_value(ts) > _ts_sort_value(session.last_ts):
                session.last_ts = ts
            idx += 1
        session.history_index = max(session.history_index, idx)

    def _add_event(self, fm: FlowMeta, ev_type: str, text: Optional[str], ts: datetime) -> int:
        session = fm.session
        if text is None:
            text = ''
        if not isinstance(text, str):
            text = str(text)
        event_id = len(session.events)
        event = FlowEvent(id=event_id, flow_id=fm.flow_id, type=ev_type, timestamp=ts, text=text)
        session.events.append(event)
        session.flow_events.setdefault(fm.flow_id, []).append(event_id)
        if fm.flow_id not in session.flow_order:
            session.flow_order.append(fm.flow_id)
        fm.last_ts = ts
        ts_value = _ts_sort_value(ts)
        if session.start_ts is None or ts_value < _ts_sort_value(session.start_ts):
            session.start_ts = ts
        if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
            session.last_ts = ts
        if session.date is None and isinstance(ts, datetime):
            try:
                session.date = ts.date().isoformat()
            except Exception:
                pass
        return event_id

    def _process_line(self, line: str) -> None:
        m = _LINE_RE.match(line.strip())
        if not m:
            return
        ts = _parse_ts(m.group("ts"))
        flow_id = m.group("flow")
        body = m.group("body")
        fm = self._ensure_flow(flow_id)
        session = fm.session
        if session.start_ts is None:
            session.start_ts = ts
            if session.date is None:
                session.date = ts.date().isoformat()
        if body.startswith("data: "):
            payload = body[6:]
            try:
                obj = json.loads(payload)
            except Exception:
                return
            typ = obj.get("type")
            if typ == "response.input_text.delta":
                delta = obj.get("delta")
                if isinstance(delta, str):
                    ev = self._ensure_user_event(fm)
                    buf = fm.buffers.get("user_message", "") + delta
                    fm.buffers["user_message"] = buf
                    ev.text = buf
                    ev.timestamp = ts
                    fm.last_ts = ts
                    ts_value = _ts_sort_value(ts)
                    if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
                        session.last_ts = ts
            elif typ == "response.input_text.done":
                text = obj.get("text") if isinstance(obj.get("text"), str) else None
                if text is None:
                    text = fm.buffers.pop("user_message", "")
                else:
                    fm.buffers.pop("user_message", None)
                ev = self._ensure_user_event(fm)
                ev.text = text
                ev.timestamp = ts
                fm.last_ts = ts
                ts_value = _ts_sort_value(ts)
                if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
                    session.last_ts = ts
            elif typ == "response.output_item.done":
                item = obj.get("item")
                if isinstance(item, dict) and item.get("type") == "message" and item.get("role") == "user":
                    texts = []
                    for c in item.get("content") or []:
                        if isinstance(c, dict) and isinstance(c.get("text"), str):
                            texts.append(c["text"])
                    text = "\n".join(texts)
                    ev = self._ensure_user_event(fm)
                    ev.text = text
                    ev.timestamp = ts
                    fm.last_ts = ts
                    ts_value = _ts_sort_value(ts)
                    if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
                        session.last_ts = ts
            elif typ in {"response.output_text.delta", "response.output_text.done"}:
                item_id = obj.get("item_id") or ""
                key = f"agent_message::{item_id}"
                text: Optional[str]
                if typ.endswith(".delta"):
                    delta = obj.get("delta")
                    if isinstance(delta, str) and delta:
                        text = fm.buffers.get(key, "") + delta
                        fm.buffers[key] = text
                    else:
                        text = fm.buffers.get(key, "")
                else:
                    text = obj.get("text") if isinstance(obj.get("text"), str) else None
                    if text is None:
                        text = fm.buffers.get(key, "")
                    fm.buffers.pop(key, None)

                ev_key = key
                ev_id = fm.event_ids.get(ev_key)
                if ev_id is None:
                    ev_id = self._add_event(fm, "agent_message", text or "", ts)
                    fm.event_ids[ev_key] = ev_id
                ev = session.events[ev_id]
                if isinstance(text, str):
                    ev.text = text
                ev.timestamp = ts
                fm.last_ts = ts
                ts_value = _ts_sort_value(ts)
                if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
                    session.last_ts = ts
            elif typ in {"response.reasoning_summary_text.delta", "response.reasoning_summary_text.done"}:
                item_id = obj.get("item_id") or ""
                summary_index = obj.get("summary_index")
                key = f"agent_reasoning::{item_id}:{summary_index}"
                text: Optional[str]
                if typ.endswith(".delta"):
                    delta = obj.get("delta")
                    if isinstance(delta, str) and delta:
                        text = fm.buffers.get(key, "") + delta
                        fm.buffers[key] = text
                    else:
                        text = fm.buffers.get(key, "")
                else:
                    text = obj.get("text") if isinstance(obj.get("text"), str) else None
                    if text is None:
                        text = fm.buffers.get(key, "")
                    fm.buffers.pop(key, None)

                ev_key = key
                ev_id = fm.event_ids.get(ev_key)
                if ev_id is None:
                    ev_id = self._add_event(fm, "agent_reasoning", text or "", ts)
                    fm.event_ids[ev_key] = ev_id
                ev = session.events[ev_id]
                if isinstance(text, str):
                    ev.text = text
                ev.timestamp = ts
                fm.last_ts = ts
                ts_value = _ts_sort_value(ts)
                if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
                    session.last_ts = ts
            elif typ == "response.function_call_arguments.done":
                text = _format_tool_args(obj.get("arguments") or obj.get("text"))
                self._add_event(fm, "function_call", text, ts)
            elif typ == "response.completed":
                resp = obj.get("response")
                if isinstance(resp, dict):
                    usage = resp.get("usage", {}) if isinstance(resp.get("usage"), dict) else resp.get("usage") or {}
                    total = usage.get("total_tokens") if isinstance(usage, dict) else None
                    if isinstance(total, int):
                        session.tokens_total = total
                    status = resp.get("status")
                    summary_bits = []
                    if isinstance(status, str) and status:
                        summary_bits.append(f"status: {status}")
                    if isinstance(total, int):
                        summary_bits.append(f"total_tokens: {total}")
                    out_tokens = usage.get("output_tokens") if isinstance(usage, dict) else None
                    if isinstance(out_tokens, int):
                        summary_bits.append(f"output_tokens: {out_tokens}")
                    text = ", ".join(summary_bits) if summary_bits else "response.completed"
                    self._add_event(fm, "response_completed", text, ts)
        fm.last_ts = ts
        ts_value = _ts_sort_value(ts)
        if session.last_ts is None or ts_value > _ts_sort_value(session.last_ts):
            session.last_ts = ts

    def _refresh_locked(self) -> None:
        if not self.log_path.exists():
            return
        stat = self.log_path.stat()
        if stat.st_size < self._offset or stat.st_mtime < self._last_mtime:
            self._reset_locked()
        self._load_history_locked()
        with self.log_path.open("r", encoding="utf-8", errors="replace") as fh:
            if self._offset:
                fh.seek(self._offset)
            for line in fh:
                self._process_line(line)
            self._offset = fh.tell()
        self._last_size = stat.st_size
        self._last_mtime = stat.st_mtime
        if self._history_updated and self.sessions:
            for session in self.sessions.values():
                self._sync_history_for_session(session)
            self._history_updated = False

    def refresh(self) -> None:
        with self._lock:
            self._refresh_locked()

    def get_session(self, session_id: str) -> Optional[SessionData]:
        self.refresh()
        with self._lock:
            return self.sessions.get(session_id)

    def iter_sessions(self) -> Iterable[SessionData]:
        self.refresh()
        with self._lock:
            return list(self.sessions.values())


_CACHE = SSEDataCache(Path(DEFAULT_LOG_DIR))


def _event_to_dict(ev: FlowEvent) -> Dict[str, object]:
    return {
        "id": ev.id,
        "type": ev.type,
        "timestamp": ev.timestamp.isoformat(),
        "text": ev.text,
        "flow_id": ev.flow_id,
    }


def read_current_entries(base_dir: str = DEFAULT_LOG_DIR, date: Optional[datetime] = None) -> List[Entry]:
    target_date = date.date() if isinstance(date, datetime) else None
    entries: List[Entry] = []
    for session in _CACHE.iter_sessions():
        for ev in session.events:
            if target_date and ev.timestamp.date() != target_date:
                continue
            entries.append(Entry(timestamp=ev.timestamp, session_id=session.session_id, flow_id=str(ev.id), text=ev.text))
    entries.sort(key=lambda e: e.timestamp)
    return entries


def scan_sessions(base_dir: str = DEFAULT_LOG_DIR) -> List[SessionSummary]:
    summaries: List[SessionSummary] = []
    # Use the flows_dir from the cache which handles both naming conventions
    flows_dir = _CACHE.flows_dir
    for session in _CACHE.iter_sessions():
        date = session.date or (session.last_ts.date().isoformat() if session.last_ts else "unknown")
        path = flows_dir / session.session_id
        first_prompt = _first_user_text(session)
        summaries.append(SessionSummary(
            session_id=session.session_id,
            fullname=session.fullname,
            date=date,
            tokens_total=session.tokens_total,
            path=path,
            last_ts=session.last_ts,
            first_prompt=first_prompt,
            last_event_id=session.events[-1].id if session.events else -1,
        ))
    summaries.sort(key=lambda s: (s.last_ts or datetime.min), reverse=True)
    return summaries


def session_events(base_dir: str, session_id: str) -> List[Dict]:
    session = _CACHE.get_session(session_id)
    if not session:
        return []
    events = sorted(session.events, key=lambda ev: (_ts_sort_value(ev.timestamp), ev.id))
    return [_event_to_dict(ev) for ev in events]


def session_contents(base_dir: str, session_id: str, flow_type: Optional[str] = None, flow_id: Optional[int] = None) -> List[Dict]:
    session = _CACHE.get_session(session_id)
    if not session:
        return []
    if flow_id is not None:
        try:
            ev = next(ev for ev in session.events if ev.id == flow_id)
        except StopIteration:
            return []
        return [{"timestamp": ev.timestamp.isoformat(), "text": ev.text, "type": ev.type}]
    if flow_type:
        out = []
        for ev in session.events:
            if ev.type == flow_type:
                out.append({"timestamp": ev.timestamp.isoformat(), "text": ev.text, "type": ev.type})
        return out
    return []


def session_flows(base_dir: str, session_id: str) -> List[Dict]:
    session = _CACHE.get_session(session_id)
    if not session:
        return []
    items: List[Dict] = []
    ordered_events = sorted(session.events, key=lambda ev: (_ts_sort_value(ev.timestamp), ev.id))
    for idx, ev in enumerate(ordered_events):
        items.append({
            "index": idx,
            "type": ev.type,
            "count": 1,
            "last_text": ev.text,
            "last_ts": ev.timestamp.isoformat(),
        })
    return items


def session_turn_count(base_dir: str, session_id: str) -> int:
    session = _CACHE.get_session(session_id)
    if not session:
        return 0
    return len(session.flow_order)


def _label(ev_type: str) -> str:
    return _LABELS.get(ev_type, ev_type.replace("_", " ").title())


def _render_state_diagram(session: SessionData, flow_ids: List[str], per_turn: Optional[int] = None) -> str:
    lines = ["stateDiagram-v2"]
    if not flow_ids:
        lines.append('state "no events"')
        return "\n".join(lines)
    for idx, flow_id in enumerate(flow_ids, start=1):
        ev_ids = session.flow_events.get(flow_id, [])
        if per_turn:
            ev_ids = ev_ids[:per_turn]
        if not ev_ids:
            continue
        lines.append(f"state Turn{idx} {{")
        prev = None
        for eid in ev_ids:
            if eid >= len(session.events):
                continue
            ev = session.events[eid]
            alias = f"E{eid}"
            label = f"#{eid} {_label(ev.type)}"
            safe_label = label.replace('"', '\\"')
            lines.append(f"    state \"{safe_label}\" as {alias}")
            if prev is None:
                lines.append(f"    [*] --> {alias}")
            else:
                lines.append(f"    {prev} --> {alias}")
            prev = alias
        lines.append("}")
    return "\n".join(lines)


def _first_user_text(session: SessionData) -> str:
    ordered = sorted(session.events, key=lambda ev: (_ts_sort_value(ev.timestamp), ev.id))
    for ev in ordered:
        if ev.type == 'user_message' and isinstance(ev.text, str) and ev.text.strip():
            return ev.text
    return ''


def session_fsm(base_dir: str, session_id: str, last_turns: Optional[int] = 3, max_events: Optional[int] = None, per_turn: Optional[int] = None) -> str:
    session = _CACHE.get_session(session_id)
    if not session:
        return "stateDiagram-v2\nstate \"not found\""
    flows = session.flow_order[-last_turns:] if last_turns else session.flow_order
    return _render_state_diagram(session, flows, per_turn)


def session_fsm_page(base_dir: str, session_id: str, page: int = 0, turns_per_page: int = 8, per_turn: Optional[int] = None) -> str:
    session = _CACHE.get_session(session_id)
    if not session:
        return "stateDiagram-v2\nstate \"not found\""
    start = max(0, page) * max(1, turns_per_page)
    flows = session.flow_order[start:start + turns_per_page]
    if not flows:
        return 'stateDiagram-v2\nstate "no turns"'
    return _render_state_diagram(session, flows, per_turn)


def _render_flow(flow_ids: List[int], session: SessionData) -> List[str]:
    lines: List[str] = ["flowchart LR"]
    prev = None
    for eid in flow_ids:
        if eid >= len(session.events):
            continue
        ev = session.events[eid]
        alias = f"E{eid}"
        label = f"#{eid} {_label(ev.type)}"
        safe_label = label.replace('"', '\\"')
        lines.append(f"    {alias}[\"{safe_label}\"]")
        if prev is not None:
            lines.append(f"    {prev} --> {alias}")
        prev = alias
    if prev is None:
        lines.append("    A[no events]")
    return lines


def session_turn_fsm(base_dir: str, session_id: str, turn_index: int, per_turn: Optional[int] = None) -> str:
    session = _CACHE.get_session(session_id)
    if not session:
        return "flowchart LR\nA[not found]"
    if turn_index < 1 or turn_index > len(session.flow_order):
        return "flowchart LR\nA[turn out of range]"
    flow_id = session.flow_order[turn_index - 1]
    ev_ids = session.flow_events.get(flow_id, [])
    if per_turn:
        ev_ids = ev_ids[:per_turn]
    lines = _render_flow(ev_ids, session)
    return "\n".join(lines)


def session_cwd(base_dir: str, session_id: str) -> Optional[str]:
    return None


def session_first_user_prompt(base_dir: str, session_id: str) -> Optional[str]:
    return None


def history_sessions_ordered() -> List[str]:
    if not HISTORY_PATH.exists():
        return []
    latest: Dict[str, int] = {}
    try:
        import json as _json
        with HISTORY_PATH.open('r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = _json.loads(line)
                except Exception:
                    continue
                sid = obj.get('session_id')
                ts = obj.get('ts')
                if isinstance(sid, str) and isinstance(ts, int):
                    prev = latest.get(sid, -1)
                    if ts > prev:
                        latest[sid] = ts
    except Exception:
        return []
    return [sid for sid, _ in sorted(latest.items(), key=lambda kv: kv[1], reverse=True)]


def history_index_for_session(session_id: str) -> Optional[int]:
    order = history_sessions_ordered()
    try:
        return order.index(session_id)
    except ValueError:
        return None


def find_history_session_id(snippet: str) -> Optional[str]:
    if not snippet or not HISTORY_PATH.exists():
        return None
    try:
        import json as _json
        best: Optional[Tuple[int, str]] = None
        with HISTORY_PATH.open('r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = _json.loads(line)
                except Exception:
                    continue
                sid = obj.get('session_id')
                ts = obj.get('ts')
                text = obj.get('text')
                if not isinstance(sid, str) or not isinstance(ts, int) or not isinstance(text, str):
                    continue
                if snippet in text:
                    if not best or ts > best[0]:
                        best = (ts, sid)
        return best[1] if best else None
    except Exception:
        return None
