# Multi-Format Study Notes (PDF, DOCX, HTML) & Infographics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enable Knowly to generate multi-format study notes (PDF, DOCX, HTML, Markdown) with visual infographics and diagrams, delivering them directly in Telegram chat via natural language requests and 1-click inline buttons.

**Architecture:**
1. `app/infographics.py`: High-resolution visual diagrams and infographics generator. Renders PNG (via Pillow/ImageDraw) and SVG for core subjects (Physics, Math, Chemistry) and universal concept maps with formulas, vectors, and callout boxes.
2. `app/document_export.py`: Document format exporters converting study notes into:
   - **PDF:** Multi-page, publication-quality printable document via ReportLab with embedded infographic image and formula boxes.
   - **DOCX:** Formatted Word document via `python-docx` with headings, formula callouts, and embedded infographic image.
   - **HTML:** Standalone responsive HTML5 document with inline CSS and embedded SVG infographic diagram.
   - **Markdown:** Clean plain-text markdown file.
3. `app/connectors.py:send_telegram_photo`: Telegram Bot API `sendPhoto` adapter for delivering infographics directly into the chat.
4. `app/telegram_format_actions.py`: Telegram callback handler for format buttons (`k:dl:pdf:<id>`, `k:dl:docx:<id>`, `k:dl:html:<id>`, `k:dl:img:<id>`) delivering selected files on demand.
5. Integration in `app/chat_actions.py` and `app/worker.py`: Natural language intent recognition (*"конспект в pdf"*, *"инфографика по физике"*) and adding format download buttons under study notes.

**Tech Stack:** Python 3.11+, ReportLab 5.1+, python-docx 1.2+, Pillow 13.0+, Telegram Bot API (`sendDocument`, `sendPhoto`, `sendMessage`, `editMessageText`), SQLite (`work/windows-pilot/knowly.db`).

---

### Task 1: Infographics & Visual Diagrams Generator (`app/infographics.py`)

**Files:**
- Create: `app/infographics.py`
- Test: `tests/test_infographics.py`

- [ ] **Step 1: Write unit tests for infographic generation**
  - Test PNG generation for known topic (Закон Кулона, Кинематика, Квадратные уравнения).
  - Test PNG generation produces valid PNG bytes starting with `\x89PNG\r\n\x1a\n` with dimensions >= 800x600.
  - Test SVG generation produces valid XML containing `<svg ... </svg>` with diagram elements.
  - Test universal fallback infographic generator for general topics.
- [ ] **Step 2: Implement `app/infographics.py`**
  - Implement visual rendering with Pillow `Image`, `ImageDraw`, `ImageFont`:
    - Clean color palette: dark slate background (`#0F172A`), electric blue accent (`#3B82F6`), emerald (`#10B981`), amber (`#F59E0B`).
    - Diagram elements: vector arrows, charged spheres, coordinate axes, formula banner boxes, table grids.
  - Implement topic-specific renderers:
    - `_render_coulomb(draw, w, h)`: two charges (+ and -), electrostatic field lines, force vectors $F_{12}$ and $F_{21}$, inverse-square distance curve, formula box.
    - `_render_kinematics(draw, w, h)`: motion trajectory, velocity and acceleration vectors, gravity $g$, formula cards.
    - `_render_quadratic(draw, w, h)`: parabola curve, vertex, roots $x_1, x_2$, discriminant conditions.
    - `_render_universal(draw, w, h, topic, subject)`: structured concept map card.
  - Implement `generate_infographic_png(topic, subject) -> bytes`
  - Implement `generate_infographic_svg(topic, subject) -> str`
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_infographics.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(infographics): visual diagram and infographic generator in PNG and SVG`

---

### Task 2: Multi-Format Document Exporters (`app/document_export.py`)

**Files:**
- Create: `app/document_export.py`
- Test: `tests/test_document_export.py`

- [ ] **Step 1: Write unit tests for PDF, DOCX, and HTML export**
  - Test `export_pdf`: produces valid `%PDF-` bytes, contains title, subject, formula table, and embedded infographic.
  - Test `export_docx`: produces valid PK zip bytes (DOCX), contains paragraphs, headings, and image part.
  - Test `export_html`: produces valid HTML5 string with `<!DOCTYPE html>`, embedded SVG diagram, and CSS styles.
- [ ] **Step 2: Implement `app/document_export.py`**
  - Implement `export_pdf(notes, infographic_png=None) -> bytes`:
    - ReportLab Platypus `SimpleDocTemplate` with custom styles, margins, and page numbering.
    - Title banner, subject badge, formula highlight callout, embedded infographic image, problem step-by-step table, self-check flashcard block.
  - Implement `export_docx(notes, infographic_png=None) -> bytes`:
    - `docx.Document()` with custom Heading 1, Heading 2, styled bullet lists, table for formulas, and embedded image from stream.
  - Implement `export_html(notes, infographic_svg=None) -> str`:
    - Modern standalone HTML with clean CSS, responsive layout, dark/light mode, and SVG diagram.
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_document_export.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(export): multi-format study note exporters in PDF, DOCX, and HTML`

---

### Task 3: Telegram Photo Transmission in Connectors (`app/connectors.py`)

**Files:**
- Modify: `app/connectors.py:350-410`
- Test: `tests/test_telegram_send_photo.py`

- [ ] **Step 1: Write unit tests for `send_telegram_photo`**
  - Verify multipart/form-data upload to `https://api.telegram.org/bot<token>/sendPhoto`.
  - Verify photo bytes, caption, reply_markup.
  - Verify error handling on non-200 status.
- [ ] **Step 2: Implement `send_telegram_photo` in `app/connectors.py`**
  - `@limited_output async def send_telegram_photo(source, credentials, channel, photo_bytes, *, caption=None, reply_markup=None)`
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_telegram_send_photo.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(connectors): telegram photo upload and delivery for infographics`

---

### Task 4: On-Demand Format Download & Telegram Callbacks (`app/telegram_format_actions.py`)

**Files:**
- Create: `app/telegram_format_actions.py`
- Modify: `app/telegram_ui.py`
- Modify: `app/telegram_navigation.py`
- Test: `tests/test_telegram_format_actions.py`

- [ ] **Step 1: Write unit tests for format download callbacks**
  - Test callback `k:dl:pdf:<doc_id>`: loads document, exports PDF, queues/sends PDF document.
  - Test callback `k:dl:docx:<doc_id>`: exports DOCX, queues/sends DOCX document.
  - Test callback `k:dl:html:<doc_id>`: exports HTML, queues/sends HTML document.
  - Test callback `k:dl:img:<doc_id>`: generates infographic PNG and queues/sends photo.
- [ ] **Step 2: Implement `app/telegram_format_actions.py` and register in `app/telegram_ui.py`**
  - Route `dl:...` actions to `app.telegram_format_actions.handle`.
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_telegram_format_actions.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(telegram): on-demand download callbacks for PDF, DOCX, HTML, and infographics`

---

### Task 5: Conversational Intent & Format Buttons Integration (`app/chat_actions.py`, `app/worker.py`)

**Files:**
- Modify: `app/chat_actions.py`
- Modify: `app/worker.py`
- Test: `tests/test_chat_actions.py`

- [ ] **Step 1: Support natural format requests in `app/chat_actions.py`**
  - Parse: *"конспект по физике в pdf"*, *"шпаргалка в docx"*, *"инфографика по закону Кулона"*.
  - When notes are generated, attach inline download buttons:
    `[ 📊 Инфографика ]` `[ 📄 Скачать PDF ]` `[ 📝 DOCX ]` `[ 🌐 HTML ]`
- [ ] **Step 2: Update worker reply handling in `app/worker.py`**
  - When user explicitly requested PDF/DOCX/HTML or infographic, transmit that format immediately alongside the text summary.
- [ ] **Step 3: Run tests and verify**
  - `python -m unittest tests/test_chat_actions.py tests/test_study_notes.py`
- [ ] **Step 4: Commit changes**
  - Git commit `[Gemini] feat(chat): natural language format selection and download action buttons`

---

### Task 6: End-to-End Pilot Verification & Live Acceptance

**Files:**
- Modify: `AGENTS.md` (Section 5 Handoff Ledger)

- [ ] **Step 1: Run full test suite**
  - `python -m unittest tests/test_infographics.py tests/test_document_export.py tests/test_telegram_send_photo.py tests/test_telegram_format_actions.py tests/test_chat_actions.py`
- [ ] **Step 2: Restart pilot services and verify live in `@knowlytesting_bot`**
  - Send: *"Подготовь конспект по закону Кулона в pdf"* -> receive text summary, PDF file, and format buttons.
  - Click `[ 📊 Инфографика ]` -> receive high-resolution infographic photo.
  - Click `[ 📝 DOCX ]` -> receive Word document file.
- [ ] **Step 3: Update Section 5 of `AGENTS.md` and push commit**
