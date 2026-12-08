# Adaptive Web & Visual Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Overview
Implement an adaptive multimodal Web & Visual Engine that intelligently fulfills user media and learning requests by selecting the most efficient, accurate tool based on complexity and intent:
- **Track 1 (Direct Web Image Search & Download)**: When the user asks for authentic real-world photos or verified textbook illustrations ("скинь фото Сапсана", "найди схему фотосинтеза из учебника"), the engine searches the web via API (Tavily / Google / Brave / Wikimedia Commons), validates resolution & format, downloads the exact high-res image, and sends it directly with an attribution link.
- **Track 2 (Fast Article & Diagram Extraction)**: When the user asks to explain a web page or article ("прочитай статью и объясни"), the engine uses `trafilatura` to extract clean body text and extract primary diagram images in <200ms without browser overhead.
- **Track 3 (Interactive Headless Browser & Screenshot)**: When the user asks to inspect a complex interactive web page, simulation, or JS-rendered graph ("зайди на сайт симуляций и покажи скриншот"), the engine uses headless Playwright with targeted element bounding box screenshots.
- **Track 4 (Parametric 2D Code Schematics & VLM)**: When the user asks for customized, modified, or formula-heavy schematics ("нарисуй поезд в 2D и покажи векторы", "добавь силу трения"), the engine uses our sandbox Matplotlib runner and `infographic_project` 300 DPI engine.

---

## File Structure & Responsibilities

| File | Responsibility |
| --- | --- |
| `app/web_image_search.py` | Multi-provider image search (Tavily, Brave, Google CSE, Wikimedia Commons API), URL sanitation, resolution check, safe download. |
| `app/smart_reader.py` | Fast article extraction via `trafilatura` / `lxml`, extraction of article diagrams & figures, clean text summary preparation. |
| `app/playwright_capture.py` | Isolated headless browser runner, page navigation, locator-specific screenshots, timeout and graceful fallback. |
| `app/infographics.py` | Updated `classify_visual_track` router (Track 1, 2, 3, 4) and unified `generate_educational_image` orchestration. |
| `app/chat_actions.py` | Intent detection for natural queries (*"найди фото"*, *"покажи реальный пример"*, *"прочитай сайт"*, *"сделай скриншот"*). |
| `app/worker.py` | Telegram worker handling actions, instant pre-messages with emojis (🔍, 📸, 🌐, 📐), and photo/media delivery with captions. |
| `tests/test_web_image_search.py` | Unit tests for image search providers, fallbacks, and content validation. |
| `tests/test_smart_reader.py` | Unit tests for article text extraction and diagram image parsing. |
| `tests/test_adaptive_engine.py` | End-to-end routing, failure-handling, and fallback tests. |

---

## Tasks

### Task 1: Web Image Search & Direct Downloader (`app/web_image_search.py`)
- [ ] Write failing test in `tests/test_web_image_search.py`:
  - Test query formatting and domain prioritization (Wikimedia, reputable edu domains).
  - Test safe URL filtering and image MIME type checking (`image/jpeg`, `image/png`, `image/webp`).
  - Test image resolution validation (reject tiny icons, thumbnails < 300x200).
  - Test multi-provider fallback (Tavily API $\to$ Brave/Google $\to$ Wikimedia REST API).
- [ ] Implement `app/web_image_search.py`:
  - `search_web_image(query: str, count: int = 3) -> list[dict]`: returns list of verified `{url, title, source_domain, width, height}`.
  - `download_verified_image(url: str, output_path: str = None) -> tuple[bytes, str, str]`: downloads image safely with bounded streaming, verifies headers and PIL image integrity.
  - Built-in Wikimedia Commons API adapter (`https://commons.wikimedia.org/w/api.php`) for 100% free, keyless fallback on educational and scientific topics.
- [ ] Run `python -m unittest tests.test_web_image_search` to verify all tests pass.
- [ ] Commit: `[Gemini] feat(web): implement web image search and direct downloader with Wikimedia fallback`

### Task 2: Fast Clean Article & Media Reader (`app/smart_reader.py`)
- [ ] Write failing test in `tests/test_smart_reader.py`:
  - Test HTML content extraction with Trafilatura and fallback to lxml/readability.
  - Test extraction of inline figures, diagrams, and image tags with captions.
  - Test handling of timeouts, non-HTML responses, and oversized bodies.
- [ ] Implement `app/smart_reader.py`:
  - `extract_article(url_or_html: str) -> dict`: extracts `{title, text, images, author, date}`.
  - `get_primary_diagram(images: list[dict], min_area: int = 40000) -> dict | None`: picks the most relevant diagram or photo from the article.
- [ ] Run `python -m unittest tests.test_smart_reader` to verify all tests pass.
- [ ] Commit: `[Gemini] feat(web): implement smart article reader with inline diagram extraction`

### Task 3: Headless Playwright Screenshot Capture (`app/playwright_capture.py`)
- [ ] Write unit test in `tests/test_playwright_capture.py`:
  - Test mock/real browser launch with headless flags, sandbox isolation, and viewport sizing.
  - Test element screenshot (`selector` capture) vs full page capture.
  - Test timeout protection and clean process teardown.
- [ ] Implement `app/playwright_capture.py`:
  - `async capture_page_or_element(url: str, selector: str = None, timeout_seconds: float = 12.0) -> bytes | None`.
  - Graceful fallback: if Playwright or browsers are missing, log clean diagnostic and return `None` so upper layers fall back to HTTP reader.
- [ ] Run tests and verify clean execution.
- [ ] Commit: `[Gemini] feat(browser): implement headless playwright screenshot runner with graceful fallback`

### Task 4: Unified Adaptive Router Integration (`app/infographics.py`, `app/chat_actions.py`, `app/worker.py`)
- [ ] Update `app/infographics.py`:
  - Enhance `classify_visual_track(topic, context)` to distinguish:
    - `"web_image"`: real photos, authentic historical or physical objects ("найди фото", "покажи как выглядит в жизни").
    - `"web_inspect"`: web links, article explanations ("прочитай статью", "разбери страницу").
    - `"browser_screenshot"`: interactive apps, specific site captures ("зайди на сайт...", "сделай скриншот").
    - `"dynamic_diagram"`: 2D parametric schematics with vectors, physics formulas, modifications ("нарисуй в 2d", "покажи схему", "добавь силу трения").
    - `"ai_photorealism"`: artistic/concept generative illustrations without text ("сгенерируй концепт-арт").
  - In `generate_educational_image`: execute the chosen track with automatic fallback to alternative tracks on failure.
- [ ] Update `app/chat_actions.py`:
  - Add natural intent parsing for web image searches and site captures without forcing command prefixes.
- [ ] Update `app/worker.py`:
  - Contextual pre-messages:
    - Web image: *"Секунду, ищу реальное фото в энциклопедиях и проверенных источниках... 🔍"*
    - Browser: *"Секунду, открываю веб-страницу и готовлю скриншот... 🌐"*
    - Schematic: *"Секунду, рассчитываю физические параметры и строю 2D-схему... 📐"*
  - Delivery with clean attribution link and formula caption.
- [ ] Write integration test in `tests/test_adaptive_engine.py` covering all 4 tracks.
- [ ] Commit: `[Gemini] feat(engine): integrate adaptive multi-track router into worker and chat actions`

### Task 5: End-to-End Verification & Documentation
- [ ] Run complete test suite: `python -m tools.check_backend` and `ruff check`.
- [ ] Test live in Telegram with queries:
  1. *"найди реальное фото поезда Сапсан"* $\to$ Track 1 (Real web photo with source).
  2. *"нарисуй поезд в 2д и включи элементы кинематики"* $\to$ Track 4 (Matplotlib vector diagram).
  3. *"а теперь сделай поезд красным и добавь силу трения"* $\to$ Track 4 (Interactive code modification).
- [ ] Update `AGENTS.md` Live Handoff Ledger.
