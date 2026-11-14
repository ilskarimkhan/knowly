# Proactive Chat-First Agent (Phase 2): In-Chat Study Notes, Flashcards & Document Generation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable Knowly to generate structured, high-yield study notes, downloadable document files, and interactive self-check flashcards directly inside the Telegram chat, accessible via natural language commands (e.g. "Сделай конспект по закону Кулона") and 1-click inline buttons on task cards.

**Architecture:**
1. `app/study_notes.py`: Core domain logic for generating structured study notes (formulas, theoretical breakdown, step-by-step example problem, and self-check questions) and generating flashcards. Stores notes in `documents` so they synchronize with Mini App.
2. `app/connectors.py:send_telegram_document`: Native Telegram Bot API `sendDocument` adapter to transmit `.md` / `.txt` study sheets directly to the chat.
3. `app/chat_actions.py`: Intent parser addition to detect note requests (*"Сделай конспект..."*, *"Подготовь шпаргалку..."*), plus adding `[ 📝 Конспект ]` button on created task cards.
4. `app/telegram_study_notes.py`: Telegram callback handler for flashcards (`k:fc:q:...`, `k:fc:a:...`) allowing in-chat card flipping and self-testing without external webviews.
5. Integration in `app/worker.py`: Worker dispatch handling for study note generation jobs and document replies.

**Tech Stack:** Python 3.11+, FastAPI, SQLite (`work/windows-pilot/knowly.db`), Telegram Bot API (`sendDocument`, `sendMessage`, `editMessageText`), Groq LLM (with fallback knowledge base for zero-token local execution).

---

### Task 1: Document Transmission via Telegram Bot API (`app/connectors.py`)

**Files:**
- Modify: `app/connectors.py:280-350`
- Test: `tests/test_telegram_send_document.py`

- [ ] **Step 1: Write unit tests for `send_telegram_document`**
  - Verify multipart/form-data upload to `https://api.telegram.org/bot<token>/sendDocument`.
  - Verify filename, caption (bounded to 1024 chars), and `reply_markup` encoding.
  - Verify error handling on non-200 responses.
- [ ] **Step 2: Implement `send_telegram_document` in `app/connectors.py`**
  - Implement `@limited_output async def send_telegram_document(source, credentials, channel, file_bytes, filename, *, caption=None, reply_markup=None)`
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_telegram_send_document.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(connectors): telegram document upload and delivery`

---

### Task 2: Study Notes & Flashcard Generator (`app/study_notes.py`)

**Files:**
- Create: `app/study_notes.py`
- Test: `tests/test_study_notes.py`

- [ ] **Step 1: Write unit tests for study notes generation**
  - Test topic extraction and subject detection.
  - Test structured markdown note generation (definitions, formulas, units, example problem, self-check).
  - Test flashcard extraction (questions and answers).
  - Test saving to `documents` table for Mini App synchronization.
- [ ] **Step 2: Implement `app/study_notes.py`**
  - Pre-curated high-yield templates for core subjects (Physics, Math, Chemistry, Biology) for instant offline generation, with LLM augmentation if cloud grant is active.
  - Formatting helpers: Telegram HTML/Markdown summary + raw Markdown file bytes.
  - Flashcard storage in database for in-chat interactive review.
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_study_notes.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(study_notes): structured study notes and flashcards generator`

---

### Task 3: Conversational Intent & Task Card Integration (`app/chat_actions.py`, `app/worker.py`)

**Files:**
- Modify: `app/chat_actions.py`
- Modify: `app/worker.py`
- Test: `tests/test_chat_actions.py`

- [ ] **Step 1: Add conversational note intent parsing in `app/chat_actions.py`**
  - Parse: *"Подготовь конспект по физике"*, *"Сделай конспект: Закон Кулона"*, *"Шпаргалка по алгебре"*.
  - Add button `[ 📝 Конспект ]` (`k:sn:<task_id>`) to task confirmation cards.
- [ ] **Step 2: Handle `sn:` (study note) callback in `app/telegram_task_actions.py`**
  - Clicking `[ 📝 Конспект ]` generates study note for that task's subject and title.
- [ ] **Step 3: Integrate with `app/worker.py`**
  - When note intent is recognized, generate notes, enqueue text reply and document upload.
- [ ] **Step 4: Run tests and verify**
  - `python -m unittest tests/test_chat_actions.py`
- [ ] **Step 5: Commit changes**
  - Git commit `[Gemini] feat(chat): conversational study note requests and task card buttons`

---

### Task 4: In-Chat Interactive Flashcards (`app/telegram_study_notes.py`)

**Files:**
- Create: `app/telegram_study_notes.py`
- Modify: `app/telegram_ui.py`
- Test: `tests/test_telegram_flashcards_ui.py`

- [ ] **Step 1: Write unit tests for in-chat flashcard navigation**
  - Test `k:fc:q:<note_id>:<card_idx>` (show question).
  - Test `k:fc:a:<note_id>:<card_idx>` (reveal answer with [ 🟢 Помню ] / [ 🔴 Повторить ]).
  - Test next card progression and completion screen.
- [ ] **Step 2: Implement `app/telegram_study_notes.py` and register in `app/telegram_ui.py`**
  - Parse actions `fc:...` in `parse_action` and route to `telegram_study_notes.handle`.
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_telegram_flashcards_ui.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(telegram): in-chat interactive flashcards with flip and score`

---

### Task 5: End-to-End Pilot Verification & Live Acceptance

**Files:**
- Modify: `AGENTS.md` (Section 5 Handoff Ledger)

- [ ] **Step 1: Verify all unit tests pass**
  - `python -m unittest tests/test_chat_actions.py tests/test_study_notes.py tests/test_telegram_send_document.py tests/test_proactive_agent.py`
- [ ] **Step 2: Live Telegram Acceptance in `@knowlytesting_bot`**
  - Request: *"Подготовь конспект по закону Кулона"*
  - Verify receipt of formatted text and attached `.md` file.
  - Click `[ 🗂 Карточки для самопроверки ]` and test card flipping directly in chat.
- [ ] **Step 3: Update `AGENTS.md` and push commit**
