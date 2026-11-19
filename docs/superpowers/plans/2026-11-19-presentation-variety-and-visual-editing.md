# [Presentation Variety & Visual Editing] Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transform presentation generation into a prompt-adaptive, two-tier AI engine creating bespoke, Canva-like presentations (.pptx and .pdf) with varied layouts, real web images, styled tables, and subject-specific content, while ensuring in-chat image modifications and mathematical graphs execute dynamically without refusals.

**Architecture:** 
1. **Two-Tier Presentation Intelligence:**
   - **Tier 1 (Fast Prompt Analyzer):** Evaluates user prompt, detects exact discipline (`subject`), intended audience (school, university, executive), presentation archetype (exploratory, comparative, process/how-to, thesis/pitch), and selects matching visual palette (`nature_emerald`, `cyber_indigo`, `crimson_amber`, `dark_slate`, `editorial_sand`).
   - **Tier 2 (Strong LLM Deck Architect):** Uses multi-provider reasoning (Gemini/Groq Llama 3.3 70B) to generate a rich, topic-unique slide structure with varied slide archetypes (`hero_quote`, `split_image`, `comparison_table`, `timeline_process`, `kpi_metrics`, `cards_grid`, `qa_interactive`, `conclusions`).
   - **Visual Asset Integrator:** Automatically queries `app.web_image_search` for verified open-source web photos (e.g. chloroplasts for photosynthesis) and binds high-res infographics to relevant slides.
2. **In-Chat Visual Modification & Exact Graph Routing:**
   - Enhance `app/reflex_gate.py` and `app/session_context.py` to classify phrases like `сделай тело m красным`, `перекрась в зеленый`, `не вижу график` directly to `IntentType.MODIFY_VISUAL` bound to the user's `active_visual`.
   - Upgrade `app/infographics.py` (`render_parametric_scene`) to draw mathematical damped/harmonic oscillations ($x(t) = A_0 e^{-\delta t} \cos(\omega t)$) and apply requested colors without fallback refusals.

**Tech Stack:** Python 3.11+, python-pptx, ReportLab, Matplotlib, Pillow, asyncio, httpx, regex, unittest.

**Spec:** User feedback from Telegram testing on 2026-11-19 (3 screenshot proofs: `media_1795107806693_cc5a7d3e.png`, `media_1795107806699_83e16d4f.png`, `media_1795107806701_414f6f2b.png`) and two-tier adaptive prompt requirements.

---

## Global Constraints

- **Zero Raw LaTeX:** All formula output must be formatted in clean Unicode, Matplotlib MathText, or ReportLab/pptx styled runs.
- **Zero Refusal on In-Chat Visual Modifications:** Never advise the user to open Photoshop or Paint. The engine must re-render or modify the diagram directly and return the new image to Telegram.
- **Topic-Driven Presentation Content:** Every presentation must be uniquely tailored to the user's prompt. Never output generic physics boilerplate («перевести в систему СИ», «выбрать координатную ось») for non-physics topics.
- **Strict Backward Compatibility:** Keep all existing signatures working and ensure all unit tests continue to pass.
- **Commit Format:** Every commit must start with `[Gemini]`.

---

## Review Focus

1. Does `classify_intent_fast("сделай тело m красным")` route to `IntentType.MODIFY_VISUAL` with `color="red"`?
2. Does `Нарисуй график затухающих колебаний` generate an actual damped sinusoidal wave $x(t) = A e^{-\gamma t} \cos(\omega t)$ instead of a box with $\vec{v}$?
3. Does requesting a color change immediately return an updated image with the target color applied to the object/curve?
4. Does generating a presentation on "Фотосинтез" correctly classify as "Биология" and render specialized biological slides (chloroplasts, light/dark phases, chemical equations, web illustration, comparative table)?
5. Do presentations feature diverse layouts (hero, table, split-image, timeline, cards, KPI) rather than a single repeating card template?
6. Does the prompt analyzer dynamically pick palette, slide archetypes, and tone based on user instructions?

---

## File Structure

| File | Responsibility |
| --- | --- |
| `app/reflex_gate.py` | Detects visual modification intents (`сделай X Y`, `перекрась`, `поменяй цвет`, `не вижу X`) and sets `is_modification=True` |
| `app/session_context.py` | Fixes entity detection so "график колебаний" maps to `график`, not `пружина` |
| `app/infographics.py` | Renders accurate mathematical oscillation plots, parametric scene colors, and executes in-chat diagram updates |
| `app/study_notes.py` | Subject detection from topic (`Фотосинтез` -> `Биология`), domain-specific content generation, elimination of physics boilerplate |
| `app/presentation_generator.py` | Two-tier presentation generation: prompt analyzer, strong deck architect, Canva-style slide layouts (Hero, Split Image, Table, Timeline, Cards, KPI, QA) and web image integration |
| `tests/test_visual_editing_and_presentation_variety.py` | Dedicated test suite verifying visual modifications, curve rendering, topic detection, and presentation diversity |

---

## Tasks

### Task 1: In-Chat Visual Modification NLU and Graph Entity Routing
- [ ] **1.1 Write failing tests** in `tests/test_visual_editing_and_presentation_variety.py`:
  - Test `classify_intent_fast` for "сделай тело m красным" -> `IntentType.MODIFY_VISUAL`, `attributes["color"] == "red"`.
  - Test `classify_intent_fast` for "перекрась график в зеленый" -> `IntentType.MODIFY_VISUAL`, `attributes["color"] == "green"`.
  - Test `classify_intent_fast` for "не вижу графики колебаний на этом фото" -> `IntentType.MODIFY_VISUAL` / `GENERATE_VISUAL`.
  - Test `detect_visual_entity("Нарисуй график затухающих колебаний")` -> "график" (not "пружина").
- [ ] **1.2 Update `app/session_context.py`**:
  - Reorder and refine `detect_visual_entity` so that phrases containing "график" or "зависимость" prioritize "график" before mechanical oscillator tags.
- [ ] **1.3 Update `app/reflex_gate.py`**:
  - Add flexible regex patterns in `extract_deterministic_intent` and `_is_visual_request` for:
    - `(?:сделай|покрась|перекрась|измени цвет)\s+(?:тело\s+m|поезд|вагон|график|брусок|линию|фон)?\s*(?:в\s+)?(красный|синий|зеленый|желтый|черный|оранжевый)`
    - `не вижу\s+(.+?)(?:\s+на\s+(?:этом\s+)?(?:фото|картинк|схем))?$`
  - Extract the requested color into `attrs["color"]` and mark `is_modification=True`.
- [ ] **1.4 Verify tests pass** for Task 1.

### Task 2: Accurate Mathematical Curves and In-Chat Diagram Modification
- [ ] **2.1 Write failing tests** in `tests/test_visual_editing_and_presentation_variety.py`:
  - Test `render_parametric_scene(topic="график затухающих колебаний", entity="график")` generates image bytes containing sinusoidal oscillation and envelope.
  - Test `render_parametric_scene(topic="механика", entity="тело m", color="red")` renders with red body color `#DC2626`.
  - Test `generate_dynamic_diagram` or `render_parametric_scene` preserves user modifications without throwing errors.
- [ ] **2.2 Update `app/infographics.py` (`render_parametric_scene`)**:
  - Add dedicated rendering branch for `entity in ("график", "осциллятор", "колебания")` or queries mentioning "затухающ" / "колебан":
    - Plot damped harmonic curve $x(t) = A_0 e^{-\delta t} \cos(\omega t)$ with upper/lower envelope $\pm A_0 e^{-\delta t}$ in dashed `#94A3B8`.
    - Add grid, axes $t$ (время, с) and $x$ (смещение, м), equilibrium line $x=0$, amplitude markers $A_0$.
    - Add formula banner: $x(t) = A_0 e^{-\delta t} \cos(\omega t + \phi_0)$.
  - Add color parameter propagation so `color="red"`, `color="green"`, etc., dynamically style the primary object (block, curve, train, pendulum).
- [ ] **2.3 Verify tests pass** for Task 2.

### Task 3: Intelligent Subject Detection and Elimination of Presentation Boilerplate
- [ ] **3.1 Write failing tests** in `tests/test_visual_editing_and_presentation_variety.py`:
  - Test `detect_subject_from_topic("Фотосинтез")` returns `"Биология"`.
  - Test `detect_subject_from_topic("Закон всемирного тяготения")` returns `"Физика"`.
  - Test `detect_subject_from_topic("Реакция нейтрализации")` returns `"Химия"`.
  - Test `generate_study_notes` for "Фотосинтез" does not contain generic physics phrases like "системе СИ" or "знаки проекций".
- [ ] **3.2 Update `app/study_notes.py`**:
  - Implement `detect_subject_from_topic(topic: str) -> str` using comprehensive academic keyword mappings.
  - In `generate_study_notes`, when `subject == "Общее"`, invoke `detect_subject_from_topic(clean_topic)`.
  - Replace generic fallback summary and cards with subject-aware templates (Biology: cellular structures, pathways, functions; Chemistry: reagents, equations, conditions; History: dates, causes, consequences; Physics: laws, models, experiments).
  - Update `generate_deep_study_notes` with resilient multi-provider fallback and explicit subject grounding in the LLM prompt.
- [ ] **3.3 Verify tests pass** for Task 3.

### Task 4: Two-Tier Prompt-Adaptive Presentation Engine (Canva-Style PPTX/PDF with Real Web Images)
- [ ] **4.1 Write failing tests** in `tests/test_visual_editing_and_presentation_variety.py`:
  - Test prompt analysis tier: `analyze_presentation_prompt(user_prompt)` correctly extracts subject, archetype, tone, and recommended palette.
  - Test strong deck architect: generates varied slide models (Hero, Split Image, Table, Timeline, KPI, Cards, QA).
  - Test layout builders in `app/presentation_generator.py`:
    - `add_hero_quote_slide`: prominent statement slide with pill badge.
    - `add_split_web_image_slide`: side-by-side web photo and styled points.
    - `add_modern_table_slide`: styled comparison table.
    - `add_timeline_process_slide`: horizontal step-by-step phases.
  - Test `generate_presentation` with biological topic "Фотосинтез" produces unique slides with `nature_emerald` palette and no physics boilerplate.
- [ ] **4.2 Implement prompt analyzer and deck architect in `app/presentation_generator.py`**:
  - `analyze_presentation_prompt`: analyzes tone (academic, business, pitch, primer), audience, and determines slide count and layouts.
  - `generate_adaptive_presentation_deck`: uses strong LLM (FreeAIRouter) to synthesize tailored slide deck schema.
  - Implement Canva-style slide builders: Hero quote, Split web image, Comparison table, Timeline process, KPI big numbers, Flashcard QA.
  - Integrate `app.web_image_search` to fetch and embed verified web photos onto relevant slides.
- [ ] **4.3 Verify tests pass** for Task 4.

### Task 5: End-to-End Regression, Bot Daemon Restart, and Live Verification
- [ ] **5.1 Run full test suite**:
  - `python -m unittest tests/test_visual_editing_and_presentation_variety.py`
  - `python -m unittest tests/test_telegram_format.py tests/test_study_pack_and_generic_api.py tests/test_advanced_features.py tests/test_full_catalog_brain.py`
- [ ] **5.2 Lint and format check**:
  - `ruff check app/ tests/ run_telegram_bot.py`
  - `ruff format --check app/ tests/ run_telegram_bot.py`
- [ ] **5.3 Restart Telegram bot runner daemon**:
  - Terminate old background daemon.
  - Start fresh `run_telegram_bot.py` process.
- [ ] **5.4 Update Ledger in `AGENTS.md` and commit**:
  - Follow AGENTS.md protocol.
- [ ] **5.5 Report results to user with specific Telegram test prompts**.
