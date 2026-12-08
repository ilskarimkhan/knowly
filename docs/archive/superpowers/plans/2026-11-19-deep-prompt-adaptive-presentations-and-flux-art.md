# Implementation Plan: Deep Prompt-Adaptive Presentations & In-Chat AI Visual Generation

## Goal
Overhaul presentation generation and in-chat visual editing based on user feedback:
1. **Unique, Prompt-Adaptive Presentations (PPTX & PDF)**:
   - Implement a Two-Tier AI architecture: Tier 1 analyzes user intent, audience, tone, subject, and optimal layout archetypes; Tier 2 (strong model) architects a bespoke multi-slide deck with zero generic boilerplate.
   - Every presentation must be unique in content, design palette, structure, and slide count.
   - Support embedding real web photos from open sources (Wikimedia/Open Access).
   - Eliminate hardcoded physics boilerplate in slide functions (`add_objectives_slide`, `add_kpi_metrics_slide`, `add_conclusions_slide`, etc.).
   - Support both `.pptx` and 16:9 widescreen landscape `.pdf` slide decks.
2. **In-Chat Visual Editing & AI Image Generation**:
   - Add Pollinations Flux fallback to `FreeAIRouter.generate_image` (free, genuine 1024x1024 Flux model with zero API keys needed).
   - In `app/brain_orchestrator.py`: ensure in-chat visual modification requests never fall into `CHAT` mode with canned refusal text.
   - Dynamic recoloring and parameter adjustments in `render_parametric_scene`.

---

## Proposed Changes

### 1. `app/ai_router.py`
- Enhance `generate_image(prompt: str) -> bytes`:
  - Try Cloudflare AI Flux (`@cf/black-forest-labs/flux-1-schnell`) if credentials are configured.
  - Automatic fallback to Pollinations Flux (`https://image.pollinations.ai/prompt/{encoded}?width=1024&height=1024&nologo=true&model=flux`).
  - High resilience and 100% availability.

### 2. `app/presentation_generator.py`
- Define `PresentationDeckSchema` & `SlideContentSchema` Pydantic models for structured Tier-2 generation.
- Implement Tier-1 `analyze_presentation_intent_fast(prompt, subject)` returning target audience, tone, palette, slide archetypes, and search queries.
- Implement Tier-2 `architect_presentation_deck(prompt, subject, analysis, timeout)`:
  - Calls `FreeAIRouter.chat_structured` with `PresentationDeckSchema`.
  - Fallback to rich domain-adaptive synthesis (`build_domain_adaptive_deck_offline`) covering Biology, History, IT/AI, Chemistry, Physics, Economics, Literature, and General Science.
- Update slide builder functions to accept and use caller-provided dynamic content:
  - `add_objectives_slide(prs, topic, subject, palette, objectives_cards=None)`: use dynamic cards if provided.
  - `add_kpi_metrics_slide(prs, title, metrics, subject, palette)`: domain-aware fallbacks (no speed of light or Coulomb charge for history/biology).
  - `add_conclusions_slide(prs, topic, subject, palette, takeaways=None)`: dynamic topic-specific takeaways.
  - `add_process_flow_slide(prs, title, steps, subject, palette)`: dynamic topic-specific steps.
  - `add_cards_slide(prs, cards, subject, palette, title=None, badge=None)`: support custom titles (e.g. "Интерактивная самопроверка", "Вопросы для аудитории").
- Overhaul `generate_presentation(notes_or_deck, infographic_png, theme)`:
  - Dynamically iterate over `deck["slides"]` and invoke the appropriate slide archetype.
  - Support downloading and embedding real web images for `split_image` slides.
- Overhaul `export_presentation_pdf(notes_or_deck, infographic_png)`:
  - Render the same dynamic slides to landscape 16:9 PDF using ReportLab `NumberedCanvas`.

### 3. `app/agentic_engine.py` & `app/reflex_gate.py`
- In `GenerateStudyArtifactTool`:
  - Support `format="presentation_pdf"` or when prompt asks for "презентацию в pdf": generate landscape 16:9 presentation PDF.
  - Invoke `architect_presentation_deck` for PPTX and PDF presentations to guarantee full prompt adaptability.
- In `app/reflex_gate.py` & `app/brain_orchestrator.py`:
  - Enhance visual modification safeguard: prevent any text refusal when user asks to modify an image.
  - Route "презентацию в pdf" to `IntentType.STUDY_ARTIFACT` with `format="presentation_pdf"`.

---

## Verification Plan
1. Unit tests in `tests/test_prompt_adaptive_presentations_and_flux.py`:
   - Test Tier-1 analyzer (`analyze_presentation_intent_fast`).
   - Test Tier-2 deck architect (`architect_presentation_deck`) with bespoke domain decks (Biology, History, CS).
   - Test PPTX generation with dynamic slide archetypes (zero physics boilerplate on non-physics topics).
   - Test Landscape 16:9 PDF presentation generation.
   - Test AI image generation with Pollinations Flux fallback.
   - Test in-chat visual modification routing without refusals.
2. Regression tests:
   - `python -m unittest tests/test_visual_editing_and_presentation_variety.py`
   - `python -m unittest tests/test_study_pack_and_generic_api.py`
   - `python -m unittest tests/test_advanced_features.py`
3. Static analysis: `ruff check` and `ruff format`.
4. Update `AGENTS.md` ledger.
5. Restart Telegram bot runner.
