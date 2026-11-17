# Master Quality, Capability Catalog & Security Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate all P0/P1 security vulnerabilities (unauthenticated endpoints, SSRF, OAuth flaws, sandbox escape), persist multi-process session/matrix state with working `k:` Telegram callbacks, expand the unified Brain & ReAct catalog to all 12 Knowly capabilities, upgrade Socratic/Research/MCDA engines from static templates to adaptive LLM reasoning, fix PDF/visual typography, and resolve worker FIFO/async reliability bugs.

**Architecture:** Six self-contained waves executed sequentially on `feat/master-quality-hardening`, each gated by TDD and independent subagent review. Shared security primitives (`app/ssrf_guard.py`, `Depends(owner)`, AST sandbox) land first, followed by durable SQLite/Postgres persistence, full 12-tool `AgenticEngine` + `ReflexGate` unification, LLM-first reasoning with deterministic offline fallbacks, Unicode export polish, and non-blocking monotonic worker delivery.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, SQLite/PostgreSQL, HTTPX, Playwright, Matplotlib/Pillow (300 DPI), ReportLab, python-pptx, openpyxl.

**Spec:** [docs/MASTER_QUALITY_PLAN.md](file:///c:/Users/ilska/Downloads/knowly/docs/MASTER_QUALITY_PLAN.md)

## Global Constraints
- Run Python commands exclusively via `.\.venv\Scripts\python.exe`.
- Every commit message MUST start with `[Gemini] ` per `AGENTS.md`.
- Whenever FastAPI routes or request/response schemas change, run `.\.venv\Scripts\python.exe -m tools.check_backend --refresh-contract` so `docs/openapi.json` stays 100% synchronized.
- Every task MUST pass `.\.venv\Scripts\python.exe -m ruff check` and `ruff format --check` with zero warnings/errors.
- Do NOT launch any live Telegram daemon or tunnel (`run_server_and_worker.py`).

## Review Focus
1. Unauthenticated callers hitting `/api/watcher/*` or `/api/auth/*` must receive `401` and authenticated callers must never be able to pass another user's `user_id`.
2. Private/loopback/metadata URLs (`127.0.0.1`, `169.254.169.254`, `[::1]`, `localhost`, `10.0.0.1`, `file://`) must be blocked across `smart_reader`, `web_watcher`, `playwright_capture`, `web_image_search`, and `WebWatchTargetTool`.
3. Every inline button emitted anywhere in `agentic_engine.py`, `socratic_tutor.py`, `chat_actions.py`, or `followup_engine.py` must carry `"k:"` via `app.telegram_ui.button()` and be recognized & handled without `400 Unknown action`.
4. Offline unit tests (`KNOWLY_OFFLINE=1` or missing API keys) must remain 100% deterministic and fast (<5s per module) when Socratic, Research, and Travel engines are upgraded to LLM-first.
5. SQL queries in new/modified persistence code must work on both SQLite and PostgreSQL (no `ORDER BY rowid`, no `CREATE TABLE` inside `db(read_only=True)`).

---

### Task 1: Security & Boundary Hardening (Auth, SSRF, OAuth, AST Sandbox)
- Create `app/ssrf_guard.py`, `tests/test_security_hardening.py`.
- Modify `app/api_web_watcher.py`, `app/api_auth_hub.py`, `app/auth_hub.py`, `app/smart_reader.py`, `app/web_watcher.py`, `app/playwright_capture.py`, `app/web_image_search.py`, `app/diagram_runner.py`, `app/infographics.py`, `app/google_connector.py`, `app/notion_github_connector.py`, `tests/test_web_watcher.py`, `tests/test_auth_hub.py`, `docs/openapi.json`.
- [ ] Complete TDD implementation, refresh OpenAPI contract, pass tests & ruff, commit `[Gemini] fix(security): enforce owner auth, ssrf guard, oauth safety, and ast diagram sandbox`.

### Task 2: Telegram `k:` Callback Routing & Durable SQL Session/Matrix Persistence
- Create `supabase/migrations/20261117000000_brain_and_connectors.sql`, `tests/test_callbacks_and_persistence.py`.
- Modify `app/db.py`, `app/schema_guard.py`, `app/agentic_engine.py`, `app/session_context.py`, `app/travel_module.py`, `app/telegram_task_actions.py`, `app/chat_actions.py`.
- [ ] Complete TDD implementation, pass tests & ruff, commit `[Gemini] feat(state): wire telegram callbacks with k-prefix and persist session and mcda state in db`.

### Task 3: Full 12-Tool Capability Catalog in Unified Brain & Smart Socratic Escape
- Create `tests/test_full_catalog_brain.py`.
- Modify `app/reflex_gate.py`, `app/agentic_engine.py`, `app/brain_orchestrator.py`.
- [ ] Complete TDD implementation, pass tests & ruff, commit `[Gemini] feat(catalog): expand unified brain and react engine to full 12-tool capability catalog`.

### Task 4: Adaptive LLM Intelligence in Socratic Tutor, Deep Research & Smart Choice MCDA
- Create `tests/test_adaptive_intelligence.py`.
- Modify `app/socratic_tutor.py`, `app/research_engine.py`, `app/travel_module.py`.
- [ ] Complete TDD implementation, pass tests & ruff, commit `[Gemini] feat(intelligence): upgrade socratic tutor, deep research, and mcda to adaptive llm synthesis`.

### Task 5: Visual Track Routing, PDF Unicode Typography & Export Polish
- Create `tests/test_visual_and_export_quality.py`.
- Modify `app/infographics.py`, `app/textbook_engine.py`, `app/document_export.py`, `app/presentation_generator.py`, `app/sheets_generator.py`, `app/study_notes.py`.
- [ ] Complete TDD implementation, pass tests & ruff, commit `[Gemini] fix(media): fix visual track routing, reportlab unicode fonts, and aspect-preserving exports`.

### Task 6: Worker Reliability — Monotonic FIFO Queue, Non-Blocking Exports & Web Watcher Tick
- Create `tests/test_worker_reliability.py`.
- Modify `app/service.py`, `app/worker.py`, `app/watch.py`, `app/web_watcher.py`, `app/proactive_agent.py`, `app/followup_engine.py`, `app/connectors.py`.
- [ ] Complete TDD implementation, verify `tests/test_delivery_concurrency.py` passes reliably, pass ruff, commit `[Gemini] fix(worker): guarantee monotonic fifo ordering, async exports, and scheduled web watcher polling`.
