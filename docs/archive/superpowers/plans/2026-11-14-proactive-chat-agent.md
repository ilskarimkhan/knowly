# Proactive Chat-First Agent (Phase 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transform Knowly into a proactive, chat-first Telegram AI agent that initiates daily morning briefings, alerts on upcoming deadlines, manages tasks conversationally via natural language, and provides interactive in-chat action buttons.

**Architecture:** 
1. A periodic proactive check-in routine integrated into `app/watch.py` (running inside the background worker) that evaluates user schedules, quiet hours, and upcoming deadlines, dispatching briefing and proximity alert jobs to Telegram with deduplicated idempotency receipts.
2. An enhanced conversational chat intent handler in `app/agent.py` / `app/worker.py` that parses natural language scheduling and task management commands (e.g., "Запланируй физику на завтра в 16:00", "Сделал математику") into executable actions accompanied by Telegram interactive action cards.
3. Enhanced Telegram inline keyboard callbacks (`k:tc:`, `k:tp:`, `k:tx:`, `k:tu:`) in `app/telegram_task_actions.py` allowing instant task completion, 1-hour postponement, cancellation, and 1-step undo directly in Telegram chat messages.

**Tech Stack:** Python 3.11+, FastAPI, SQLite (local pilot), Telegram Bot API, Groq LLM (tool actions & natural chat), asyncio.

**Spec:** User directive: "Сделать так, чтобы всё основное происходило внутри чата. Агент должен уметь напоминать, сам писать первым, отвечать, анализировать, строить планы, запоминать дедлайны... с Фазы 1 по порядку."

## Global Constraints

- Never break existing Telegram Bot API signatures or webhook secret token verification.
- Always respect user quiet hours (`quiet_start` to `quiet_end`) and timezone from `schedules` or `learning_reminders`.
- Never send duplicate proactive messages: all briefings and alerts must be idempotent with persistent deduplication keys in the database.
- Every commit must begin with `[Gemini]` and update Section 5 of `AGENTS.md`.
- No live Supabase migrations during local testing (testing runs on isolated `work/windows-pilot/knowly.db`).

## Review Focus

1. **Quiet hours boundary:** Proactive briefings must never fire when current local user time falls within quiet hours (e.g., 22:00–08:00).
2. **Alert deduplication:** A task deadline alert for a specific task must never be sent twice on the same day.
3. **Natural language scheduling timezone awareness:** When user says "в 16:00", the parsed deadline must be localized to the user's configured timezone.
4. **Message rate limits:** Proactive messages must queue gracefully through the existing `delivery` lane and never trigger Telegram HTTP 429 flood limits.
5. **Interactive button security:** Clicking completion/postponement buttons must verify that the Telegram chat matches the authorized agent channel binding.

---

### Task 1: Proactive Notification Engine & Receipts (`app/proactive_agent.py`)

**Files:**
- Create: `app/proactive_agent.py`
- Modify: `app/watch.py:30-80`
- Test: `tests/test_proactive_agent.py`

- [ ] **Step 1: Write unit tests for proactive alert logic**
  - Test morning briefing generation (verifies date, scheduled 45-min blocks, pending proposal count).
  - Test deadline proximity alert detection (tasks due within 2 hours).
  - Test quiet hours suppression (`in_quiet`).
  - Test deduplication keys (`proactive-briefing:<user>:<date>`, `proactive-deadline:<task_id>:<due_date>`).
- [ ] **Step 2: Implement `app/proactive_agent.py`**
  - Implement `morning_briefing_due(c, user, now=None)` -> checks if current local time is after quiet_end (default 08:30) and no briefing has been sent today.
  - Implement `build_morning_briefing(c, user, now=None)` -> collects today's tasks, estimated duration, and pending proposals into a friendly conversational message with an inline button `[ 📋 Открыть задачи ]` or `[ ⚡ Проверить предложения ]`.
  - Implement `deadline_alerts_due(c, user, now=None, horizon_hours=2)` -> queries incomplete tasks with deadline between `now` and `now + 2 hours` where no alert has been sent.
  - Implement `build_deadline_alert(task, timezone)` -> returns a concise alert message with interactive buttons `[ ✅ Сделано ]` and `[ ⏰ +1 час ]`.
- [ ] **Step 3: Integrate with `app/watch.py`**
  - Add call `tick_proactive(c)` inside `tick()` in `app/watch.py` which inspects enabled sources, generates due briefings/alerts, and enqueues them via `enqueue(c, user, "reply", ...)`.
- [ ] **Step 4: Run tests and verify**
  - Run `python -m unittest tests/test_proactive_agent.py`.
- [ ] **Step 5: Commit changes**
  - Git commit `[Gemini] feat(proactive): proactive morning briefing and deadline alerts in telegram chat`.

---

### Task 2: Conversational Task Intent Handling in Chat (`app/chat_actions.py`)

**Files:**
- Create: `app/chat_actions.py`
- Modify: `app/worker.py:880-960`
- Test: `tests/test_chat_actions.py`

- [ ] **Step 1: Write unit tests for conversational task intents**
  - Test parsing phrases like:
    - *"Запланируй физику на завтра в 16:00 на 45 минут"* -> generates `create_task`.
    - *"Сделал физику"* / *"Выполнил задачу по физике"* -> generates `complete_task`.
    - *"Перенеси физику на завтра"* -> generates `postpone_task`.
  - Test prompt injection & fallback to normal chat query when no action intent is present.
- [ ] **Step 2: Implement `app/chat_actions.py`**
  - Implement fast local regex/pattern matching for unambiguous task commands (instant zero-latency execution).
  - Implement LLM function-calling / structured tool intent extraction via Groq for natural conversational variants.
  - Implement formatting of task confirmation card with inline action buttons (`[ ✅ Завершить ]`, `[ ⏰ Отложить ]`, `[ ❌ Отменить ]`).
- [ ] **Step 3: Connect `chat_actions` to worker chat dispatch in `app/worker.py`**
  - When user sends a message in private bot chat, check conversational task actions before / in parallel with general Q&A.
- [ ] **Step 4: Run tests and verify**
  - Run `python -m unittest tests/test_chat_actions.py`.
- [ ] **Step 5: Commit changes**
  - Git commit `[Gemini] feat(chat): conversational natural language task creation and updates`.

---

### Task 3: Interactive Telegram Callback Handlers for Chat Task Cards (`app/telegram_task_actions.py`)

**Files:**
- Modify: `app/telegram_task_actions.py:20-120`
- Modify: `app/telegram_ui.py:400-500`
- Test: `tests/test_telegram_chat_task_callbacks.py`

- [ ] **Step 1: Write unit tests for chat-based task callbacks**
  - Test callback `k:tc:<task_id>` (complete task): marks task completed, updates Telegram message with completion checkmark and an `[ ↩️ Отменить (Undo) ]` button.
  - Test callback `k:tp:<task_id>` (postpone task by 1 hour): updates deadline and confirms new time.
  - Test callback `k:tx:<task_id>` (cancel task): cancels task and allows 1-click restore.
- [ ] **Step 2: Implement handlers in `app/telegram_task_actions.py`**
  - Add dispatch for `tc` (task complete), `tp` (task postpone), `tx` (task cancel), `tu` (task undo).
  - Use `app.task_actions.perform` for deterministic revision-safe task execution.
  - Edit the Telegram message text in place so the chat remains clean and up-to-date.
- [ ] **Step 3: Run tests and verify**
  - Run `python -m unittest tests/test_telegram_chat_task_callbacks.py`.
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(telegram): inline interactive task completion and postpone callbacks`.

---

### Task 4: End-to-End Pilot Verification & Live Acceptance

**Files:**
- Modify: `AGENTS.md` (Section 5 Handoff Ledger)
- Verification script in `work/windows-pilot/`

- [ ] **Step 1: Restart background services (Uvicorn, Worker, Cloudflare Tunnel)**
  - Ensure all 3 daemons run cleanly.
- [ ] **Step 2: Live chat acceptance with user in Telegram (@knowlytesting_bot)**
  - Send message *"Запланируй мне подготовку к физике на завтра в 16:00 на 45 минут"*.
  - Verify bot responds with task confirmation and interactive buttons directly in chat.
  - Click `[ ✅ Завершить ]` and verify in-place message update with Undo option.
- [ ] **Step 3: Verify proactive briefing trigger**
  - Trigger briefing and verify it arrives in Telegram chat with today's focus blocks.
- [ ] **Step 4: Update Section 5 of `AGENTS.md` and push to `main`**
