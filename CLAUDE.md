# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Codex Session Dashboard - A web application for inspecting and analyzing Codex JSONL logs with a 4-pane UI displaying Sessions, Flows, Contents, and FSM diagrams. The application runs in Docker and serves on port 8001 (mapped from internal port 8000).

## Key Commands

### Development
```bash
# Backend development (Python FastAPI)
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn backend.src.main:app --reload --port 8000

# Frontend development (React + Vite)
cd frontend
npm install
npm run dev        # Development server
npm run build      # Production build
npm run preview    # Preview production build

# Docker deployment
export CODEX_HOST_DIR=$HOME/.codex
docker compose up -d --build
# Access at http://localhost:8001

# Deploy to m2 server
rsync -az --delete --exclude .git --exclude .venv --exclude node_modules ./ m2:/Users/m2/PycharmProjects/agent_live_board/
ssh m2 'cd /Users/m2/PycharmProjects/agent_live_board && docker compose up -d --build'

# Stream watcher paths
- Bot traffic is captured by mitmproxy running under `~/quantum-trading-system/agent-executors/stream_watch` on both machines.
- The dashboard relies on the `STREAM_WATCH_OUTPUT` env var (default: `~/quantum-trading-system/agent-executors/stream_watch/output/codex`).
- Make sure `docker-compose.m2.yml` (and local `docker-compose.yml`) bind this directory to `/live_codex` inside the container.

# Start stream_watch MITM on m2 (uses shared `mitm` tmux session; logs live under ~/quantum-trading-system/agent-executors/stream_watch)
ssh m2 <<'EOS'
source ~/anaconda3/etc/profile.d/conda.sh >/dev/null 2>&1
conda activate quantum >/dev/null 2>&1
tmux send-keys -t mitm "cd ~/quantum-trading-system/agent-executors/stream_watch && mitmproxy -s src/codex_sse_addon.py --listen-host 127.0.0.1 --listen-port 9110" C-m
EOS
```

## Architecture

### Backend (FastAPI)
- **Main entry**: `backend/src/main.py` - FastAPI application serving both API and static frontend
- **Core logic**: `backend/src/reader.py` - Handles JSONL log parsing, session management, and data aggregation
- **Static serving**: Frontend build is copied to `backend/static/` in Docker and served at root path

### Frontend (React)
- **Entry point**: `frontend/src/main.jsx`
- **Main component**: `frontend/src/App.jsx` - 4-pane dashboard with session list, flow events, content viewer, and FSM visualization
- **Mermaid integration**: `frontend/src/Mermaid.jsx` - Renders FSM diagrams using Mermaid.js
- **Build system**: Vite for fast development and optimized production builds

### Data Flow
1. **Log Source**: Reads Codex SSE captures from configurable directory (default: `/d/data/stream_watch/output/codex`)
2. **Processing**: Backend tails SSE logs incrementally, extracts events from `response.*.done` entries
3. **API Endpoints**:
   - `GET /api/sessions` - List sessions ordered by Codex history
   - `GET /api/flows` - Get flow events for a session
   - `GET /api/contents` - Get content for specific event
   - `GET /api/fsm` - Generate FSM diagram for session turns
   - `GET /api/fsm_page` - Paginated FSM for large sessions
   - `POST /api/resume` - Resume a Codex session in Terminal or tmux

### Docker Configuration
- Multi-stage build: Node.js for frontend, Python slim for runtime
- Volumes mount host Codex logs read-only
- Environment variables:
  - `CODEX_LOG_DIR`: Container log path (default: `/root/.codex/sessions`)
  - `CODEX_HOST_DIR`: Host directory to mount (default: `$HOME/.codex`)
  - `CODEX_SSE_DIR`: Alternative SSE directory path
  - `CODEX_TRUST_LEVEL`: Trust level for resumed sessions (default: `trusted`)

## Key Design Patterns

### Session Management
- Sessions tracked via unique IDs from Codex logs
- History ordering based on `~/.codex/history.jsonl` for recency
- Token usage aggregated from `token_count` events

### FSM Generation
- Events grouped into "turns" starting at `user_message`
- Configurable limits: `last_turns` (default 3), `per_turn` (default 300 events)
- Paged mode for large sessions via `/api/fsm_page`

### Real-time Updates
- Frontend polls APIs every 3-5 seconds for live updates
- Backend incrementally reads append-only log files
- No write operations to log directory

## Important Notes

1. **Log Directory**: Configure via `CODEX_SSE_DIR` or `CODEX_LOG_DIR` environment variables
2. **Performance**: Large FSMs use paged "Full Flow" mode to handle sessions with many turns
3. **Resume Feature**: Integrates with macOS Terminal or tmux to resume Codex sessions
4. **CORS**: Enabled for all origins in development (adjust for production)
5. **Static Files**: Frontend build artifacts served from `backend/static/` in production
