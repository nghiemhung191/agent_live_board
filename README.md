# Codex Session Dashboard

A dashboard to inspect Codex JSONL logs. Columns: Sessions (ordered by history), Flows (unique events with id/type/timestamp), Contents (selected event text), and FSM (turns starting at `user_message`, horizontally scrollable).

## Data Source
- Location: Codex SSE captures written by the local mitmproxy instance (default `/d/data/stream_watch/output/codex`).
- Structure: `codex_sse_responses.log` contains streaming events while per-flow headers live under `codex_sse/<flow_id>/headers.json`.
- Configure via `CODEX_SSE_DIR` (or `CODEX_LOG_DIR`) if your capture directory lives elsewhere.
- The backend tails the SSE log incrementally and builds sessions/flows directly from `response.*.done` events and usage summaries.

## UI Overview
- 4 panes: Sessions | Flows | Contents | FSM.
- Flows list shows individual events with `#id`, `type`, timestamp, and a snippet. Clicking a flow or FSM node updates Contents.
- FSM groups events into “turns” (start at `user_message`). Use Full Flow (paged) for very large sessions.

## Suggested Structure
- `backend/` – Python service to read/aggregate JSONL and expose HTTP endpoints.
- `frontend/` – JS UI to render the three‑column table.
- `tests/` – Unit tests for log parsing and API.

## Run (Docker Compose)
Prerequisites: Docker Engine and Compose v2.

```bash
# Build and start the dashboard (mount host Codex logs read-only)
export CODEX_HOST_DIR=${HOME}/.codex
docker compose up -d --build
# visit http://localhost:8001
```

Environment knobs:

| Variable | Purpose | In-container default |
| --- | --- | --- |
| `CODEX_LOG_DIR` | Codex session archive path inside the container | `/root/.codex/sessions` |
| `CODEX_SSE_DIR` | Explicit SSE capture directory (overrides `CODEX_LOG_DIR`) | unset |
| `CODEX_HOST_DIR` | Host directory bind-mounted into the container | `${HOME}/.codex` |

If your SSE capture lives elsewhere (for example `/d/data/stream_watch/output/codex`), either override `CODEX_SSE_DIR` or add another bind mount in `docker-compose.yml`.

## Running on Another Machine

1. **Install prerequisites** on the target host (Docker Engine + Compose v2). Ensure the machine has access to the Codex capture directory you want to inspect.
2. **Copy this repository** to the host, for example:
   ```bash
   rsync -az --delete --exclude '.git' --exclude '.venv' --exclude 'node_modules' ./ user@remote:/opt/codex-dashboard
   ```
3. **Launch the stack on the host**:
   ```bash
   ssh user@remote <<'EOS'
   set -e
   cd /opt/codex-dashboard
   export CODEX_HOST_DIR=${CODEX_HOST_DIR:-$HOME/.codex}
   docker compose up -d --build
   EOS
   ```
4. **Access the dashboard**:
   - Same network: browse to `http://remote-host:8001`.
   - Across networks: tunnel the port (`ssh -N -L 8001:localhost:8001 user@remote`) and open `http://localhost:8001` locally.

Troubleshooting:
- Verify the SSE directory is mounted: `docker inspect multi-agent-dashboard | jq '.[0].Mounts'`.
- Rebuild when code changes: `docker compose build app && docker compose up -d app`.
- Tail backend logs: `docker logs -f multi-agent-dashboard`.

## Key API
- `GET /api/sessions?scope=all` → sessions ordered by history (`session_id`, `fullname`, `date`, `tokens_total`, `index`).
- `GET /api/flows?session_id=...&unique=true` → unique flow events (`id`, `type`, `timestamp`, `text`).
- `GET /api/contents?session_id=...&flow_id=<id>` → contents for a single event.
- `GET /api/fsm?session_id=...` → recent turns FSM (bounded); `last_turns`, `per_turn` tune size.
- `GET /api/fsm_page?session_id=...&page=0&turns_per_page=8` → paged “Full Flow”.

## Notes
- Large FSMs: use Full Flow paging; defaults show last 12 turns; per‑turn cap is 300.
- Token counts are summarized in `token_count` rows.

- Treat logs as append‑only; the app never writes to your log directory.
