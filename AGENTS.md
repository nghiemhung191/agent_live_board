# Repository Guidelines

This document sets clear, lightweight conventions for contributing to multi_agent_dashboard. Keep changes small, focused, and in line with the structure and tooling below.

## Project Structure & Module Organization
- `backend/` — Python service (e.g., app code in `backend/src/`, configs in `backend/config/`).
- `frontend/` — Web UI (source in `frontend/src/`, static in `frontend/public/`).
- `agents/` — Agent logic, tools, and adapters.
- `tests/` — Mirrors code layout (e.g., `tests/backend/test_*.py`, `frontend/src/**/__tests__/*.test.ts`).
- `infra/` — CI, Docker, scripts, and deployment assets.
- `assets/` — Images and shared resources.
If a folder is missing, create it following this pattern.

## Build, Test, and Development Commands
- Python setup (example): `python -m venv .venv && source .venv/bin/activate && pip install -r backend/requirements.txt`
- Run backend (example): `uvicorn backend.src.main:app --reload`
- Frontend setup/run (example): `npm install --prefix frontend && npm run dev --prefix frontend`
- Tests: `pytest -q` (backend), `npm test --prefix frontend` (frontend)
- Lint/format: `ruff check --fix && black backend`, `npm run lint --prefix frontend`
Adjust paths to match actual modules.

## Coding Style & Naming Conventions
- Python: 4 spaces, type hints, docstrings. Format with Black; lint with Ruff; import order via isort. Names: modules `snake_case`, classes `PascalCase`, constants `UPPER_SNAKE_CASE`.
- JS/TS: Prettier + ESLint. Prefer TypeScript for new code. React components `PascalCase`; files `kebab-case.ts(x)` unless framework dictates otherwise.

## Testing Guidelines
- Frameworks: `pytest` (backend), Jest/Vitest (frontend). Target ≥80% line coverage for changed code.
- Names: Python `tests/test_*.py`; frontend `*.test.ts(x)` under `__tests__/` or co-located.
- Keep tests deterministic; use fixtures/factories; follow Arrange–Act–Assert.

## Commit & Pull Request Guidelines
- Use Conventional Commits: `feat:`, `fix:`, `chore:`, `docs:`, `refactor:`, `test:`.
- Commits: concise subject (≤72 chars), descriptive body when needed.
- PRs: clear description, scope of change, linked issues (`Closes #123`), screenshots for UI, notes on breaking changes and rollout.

## Security & Configuration Tips
- Use `.env` for secrets; commit `.env.example`, never real secrets. Example load: ``export $(grep -v '^#' .env | xargs)``.
- Validate inputs; sanitize logs; pin dependencies (lockfiles).
- Logs: set `CODEX_LOG_DIR` (default `~/.codex/sessions`).

## Agent-Specific Instructions
- Obey this AGENTS.md in all touched directories; prefer minimal, surgical diffs.
- Do not change unrelated files; update docs/tests alongside code; run formatters/lints before submitting.
- When structure/tooling is missing, follow the patterns and examples above and explain assumptions in the PR.
