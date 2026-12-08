# Live Telegram Presentation Pipeline, Real Assets, AI Router Models & Quality Overhaul Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Eliminate presentation template repetition, restore LLM provider connectivity (Groq / Gemini / Cerebras), enable live real-time Telegram status feedback, sanitize presentation intent topics, ensure verified real web image embedding, and eliminate remaining microfonts.

**Architecture:** 
1. Fix AI model catalog in `app/ai_router.py` to route to live Groq models (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`) preventing 404 errors during structured output generation.
2. Upgrade topic sanitization in `app/reflex_gate.py` to strip slide counts ("на 6 слайдов"), styles ("в минималистичном стиле"), and talk wrappers, isolating the pure topic.
3. Wire live multi-stage Telegram status feedback (`on_status`) through `run_telegram_bot.py`, `app/brain_orchestrator.py`, and `app/agentic_engine.py` so the user sees real-time progress.
4. Establish authoritative deck propagation in `GenerateStudyArtifactTool` so bespoke LLM slide structures are never clobbered by offline template notes.
5. Implement Wikimedia image search query cascading (topic -> english equivalent -> domain) with verified embedding.

**Tech Stack:** Python 3.11+, FastAPI, python-pptx, httpx, Pydantic, Matplotlib mathtext, Telegram Bot API.

---

## Global Constraints
- All body fonts on slides must be >= 13.5-14 pt; metadata/badges >= 11 pt.
- Zero ASCII pseudo-graphic dividers (`─────`).
- Every commit must start with `[Gemini]` and be in `feat/adaptive-canva-latex-presentations`.
- Before committing, update Section 5 in `AGENTS.md`.
- No broken or raw placeholder shapes if web images fail.

---

### Task 1: Fix AI Router Model Catalog & Fallbacks
**Files:**
- Modify: `app/ai_router.py`
- Test: `tests/test_ai_router_live_models.py`

- [ ] Inspect available models and replace stale Groq model strings (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, `deepseek-r1-distill-llama-70b`) with active models (`openai/gpt-oss-120b`, `qwen/qwen3.8-27b`, `openai/gpt-oss-20b`).
- [ ] Ensure Cerebras model fallback (`gpt-oss-120b`, `qwen-3.8-27b`).
- [ ] Add unit test verifying that `FreeAIRouter.chat_structured` successfully connects and validates a Pydantic schema without 404 errors.

### Task 2: Advanced Topic Sanitizer & Subject Extraction in Reflex Gate
**Files:**
- Modify: `app/reflex_gate.py`
- Test: `tests/test_clean_topic_sanitizer.py`

- [ ] Enhance `clean_research_topic` and `_extract_study_artifact_attrs` to remove slide counts (`на \d+ слайдов`, `\d+ слайдов`), styles (`в \w+ стиле`, `в дизайнерском стиле`, `в минималистичном стиле`), and presentation wrappers (`по выступлению`, `для презентации`).
- [ ] Fix subject detection so queries like "Как фокусироваться" map to "Психология" / "Продуктивность" and avoid false positive 'линза' from optics keywords.
- [ ] Add tests verifying clean topic extraction for `"Сделай презентацию на 6 слайдов в минималистичном стиле по квантовой физике"` -> `"Квантовая физика"` and `"Сделай презентацию в очень дизайнерском стиле по выступлению на тему Как фокусироваться"` -> `"Как фокусироваться"`.

### Task 3: Authoritative Bespoke Deck Pipeline in Agentic Engine
**Files:**
- Modify: `app/agentic_engine.py`
- Modify: `app/presentation_generator.py`
- Test: `tests/test_deck_authoritative_pipeline.py`

- [ ] In `GenerateStudyArtifactTool.execute` for `pptx` and `presentation_pdf`:
  - Run `architect_presentation_deck(topic, subject=subject)` as the primary structure.
  - Set `meta["slides"] = deck_analysis["slides"]`, `meta["title"] = deck_analysis.get("title")`, `meta["theme"] = deck_analysis.get("theme")` so offline template cards never overwrite bespoke LLM slides.
- [ ] Ensure `architect_presentation_deck` timeout is sufficient (25s) and handles fallback cleanly.
- [ ] Add unit test verifying different topics generate distinct slide decks with bespoke cards and titles.

### Task 4: Real Web Image Query Cascade & Wikimedia Commons Resilience
**Files:**
- Modify: `app/presentation_generator.py`
- Modify: `app/web_image_search.py`
- Test: `tests/test_wikimedia_query_cascade.py`

- [ ] In `fetch_presentation_image_asset`:
  - Sanitize the incoming query to clean keywords (strip prepositions, Russian case endings, filler words).
  - Add query cascade: clean topic -> English keyword mapping (e.g. "Квантовая физика" -> "Quantum mechanics") -> domain fallback.
- [ ] Test that image downloads return valid image bytes for both physics and psychology topics.

### Task 5: Live Telegram Real-Time Progress Indicator
**Files:**
- Modify: `run_telegram_bot.py`
- Modify: `app/brain_orchestrator.py`
- Modify: `app/agentic_engine.py`

- [ ] In `run_telegram_bot.py`:
  - Send an immediate acknowledgment message in chat as soon as the request arrives.
  - Implement a periodic background task keeping `sendChatAction: typing` active until completion.
  - Update the acknowledgment message with live progress steps (`• 🧠 Проектирую структуру...`, `• 🔍 Ищу научные иллюстрации...`, `• 📐 Рендерю формулы...`, `• 🎨 Собираю презентацию...`).
- [ ] In `app/brain_orchestrator.py`:
  - Forward `on_status` to `GenerateStudyArtifactTool.execute`, `ResearchTopicTool.execute`, and all artifact generators.
- [ ] In `GenerateStudyArtifactTool.execute`:
  - Emit status callbacks at each major generation milestone.

### Task 6: Microfont & Typographic Cleanup & Regression Verification
**Files:**
- Modify: `app/presentation_generator.py`
- Test: `tests/test_prompt_adaptive_presentations_and_flux.py`

- [ ] Audit all slide functions in `app/presentation_generator.py` for any text < 13.5 pt or badges < 11 pt.
- [ ] Run full test suite across the project to ensure 100% green tests.
- [ ] Run `ruff check` and `ruff format`.
- [ ] Update `AGENTS.md` Section 5 with details of all changes.
- [ ] Restart daemon bot `run_telegram_bot.py` and verify in Telegram.
