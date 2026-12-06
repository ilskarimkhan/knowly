# Knowly — полное описание проекта, архитектуры, стека, текущего состояния и планов развития

**Дата актуальности:** 2 декабря 2026 года  
**Ветка репозитория:** `feat/adaptive-canva-latex-presentations` (`HEAD: 7d1a7c4`)  
**Масштаб кодовой базы:** 249 Python-модулей в `app/`, 258 тестовых модулей в `tests/`, 64 TypeScript/React-файла в `remotion_studio/src/`, 15 подключаемых FastAPI-роутеров, 45 утилит проверки и оценки в `tools/`.

---

## Содержание

1. [Что такое Knowly (Executive Summary)](#1-что-такое-knowly-executive-summary)
2. [Общая архитектура системы](#2-общая-архитектура-системы)
3. [Полный технологический стек](#3-полный-технологический-стек)
4. [Что уже реализовано в коде (Подробный разбор модулей)](#4-что-уже-реализовано-в-коде-подробный-разбор-модулей)
5. [API-карта и структура репозитория](#5-api-карта-и-структура-репозитория)
6. [Текущие ограничения и честный статус готовности](#6-текущие-ограничения-и-честный-статус-готовности)
7. [Дорожная карта и планы развития](#7-дорожная-карта-и-планы-развития)

---

## 1. Что такое Knowly (Executive Summary)

**Knowly** — это персональный учебный помощник и мультимодальный ИИ-агент, эволюционировавший от проверяемого планировщика учебных задач к комплексной платформе, которая соединяет:
1. **Проверенный учебный цикл:** источник (Telegram / документ / календарь) → извлечённый кандидат с цитатами и признаками неопределённости → подтверждение пользователем → алгоритмическое расписание → учебные сессии и интервальное повторение.
2. **Агентное обучение и фабрику материалов:** сократический диалог (`Socratic Tutor`), научное повторение FSRS, конспекты уровня учебника (300 DPI PDF с LaTeX-формулами и инфографикой), презентации PPTX 16:9, расчётные таблицы Excel с формулами и графиками, глубокие исследования с источниками, ментальные карты.
3. **Голос, мониторинг и интеграции:** голосовой тьютор, курируемые новости, OAuth 2.0-коннекторы (Google Workspace, Notion, GitHub, Microsoft Graph), автономный мониторинг веб-страниц через Playwright.
4. **Product Launch Video Engine v6.1 (Remotion Studio):** 4-стадийный конвейер генерации кинетических launch- и editorial-видео (`16:9`, `9:16`, `1:1`) с подбором реального B-Roll, студийным аудио-сейфом, синхронизацией звука и текста, Motion/Vision QA и точечным пост-редактированием сцен прямо из Telegram.

> **Важно о статусах готовности:** основной web-frontend разрабатывается в отдельном репозитории; текущий репозиторий содержит backend (`FastAPI` + durable `worker`), Telegram-бота и Mini App, Remotion-студию, desktop-launcher и набор оценочных скриптов. Ниже чётко разделены функции, которые есть в коде, проверены в пилоте/тестах и только планируются.

| Уровень зрелости | Что к нему относится сейчас |
|---|---|
| **Реализовано и покрыто тестами** | Tiered Brain (`Reflex Gate` + `Brain Orchestrator` + `ReAct`), `FreeAIRouter` (`ai_router.py` / `ai_models.py`), `Video Engine v6.1` (`49–52` профильных unit-теста + живые рендеры `9:16`), учебное ядро (задачи, планер, сессии, Study Station, FSRS, Socratic), фабрика артефактов (PDF 300 DPI / PPTX / XLSX / Deep Research), `auth_hub`, `web_watcher`, `worker`, `sync` |
| **Проверено live / в закрытом тесте** | Telegram-бот (`@knowlytesting_bot`), Supabase PostgreSQL (ранний телефонный пилот), Groq и Gemini API, парсинг документов, планировщик, рендер портретного `9:16` launch-видео (`1080x1920`, H.264/AAC) и точечная правка сцены с калиброванным Vision QA |
| **Требует живой приёмки / настройки** | Боевые аккаунты WhatsApp Cloud API, Microsoft Teams Bot/Graph, внешние OAuth-приложения Google/Notion/GitHub, применение миграции `docs/STUDY_VERSIONS.md` к действующей Supabase, повторная приёмка на Android/телефоне (`Galaxy A51`) |
| **В планах** | Полная приёмка приватности (`Gates A–D`), корпус оценки извлечения (200+ размеченных примеров RU/KK/EN), закрытый пилот на 10–20 взрослых студентах, масштабирование async DB-пула под нагрузку |

---

## 2. Общая архитектура системы

Knowly построен по модульной **трёхслойной архитектуре** с чётким разделением быстрого диалогового контура, агентных инструментов и фоновой обработки:

```mermaid
flowchart TD
    subgraph Channels ["Каналы входа"]
        TG["Telegram Bot API и Mini App (run_telegram_bot.py, miniapp.py)"]
        WA_MS["WhatsApp Cloud API и MS Teams (api_hooks.py, api_telegram_business.py)"]
        REST["REST API /api/chat и 15 роутеров (app/main.py)"]
        DESK["Desktop / Offline Launcher (app/desktop.py)"]
    end

    subgraph Brain ["Когнитивное ядро"]
        RG["Level 1: Reflex Gate NLU <200ms (app/reflex_gate.py)"]
        BO["Brain Orchestrator и шлюзы (app/brain_orchestrator.py)"]
        AE["Level 2: ReAct Agentic Engine <=3 шага (app/agentic_engine.py)"]
        VG["Video Intake Gate 0.4 и Post-Edit Gate 0.45 (app/video_agent/)"]
    end

    subgraph AI ["Слой моделей и маршрутизации"]
        ROUTER["FreeAIRouter и реестр моделей (app/ai_router.py, app/ai_models.py)"]
        CLOUD["Google AI Studio / Groq / Cerebras / OpenRouter"]
        LOCAL["Ollama / llama.cpp / whisper.cpp / edge-tts"]
    end

    subgraph Storage ["Данные, файлы и фоновые задачи"]
        DB["Supabase PostgreSQL + pgvector + RLS / локальный SQLite"]
        WRK["Durable Worker FOR UPDATE SKIP LOCKED (app/worker.py)"]
        REM["Remotion Studio 4.0 + FFmpeg + Chromium (remotion_studio/)"]
    end

    TG --> BO
    WA_MS --> REST
    REST --> BO
    DESK --> REST
    BO --> RG
    RG --> VG
    RG --> AE
    VG --> REM
    BO --> ROUTER
    AE --> ROUTER
    VG --> ROUTER
    ROUTER --> CLOUD
    ROUTER --> LOCAL
    BO --> DB
    AE --> WRK
    WRK --> DB
```

### Ключевые архитектурные принципы

1. **Двухуровневый оркестратор (`app/brain_orchestrator.py`):**
   - **Level 1 (Fast-Path):** мгновенный классификатор `app/reflex_gate.py`, сократический тьютор, шлюз видео-брифа (`Gate 0.4`), шлюз точечного пост-редактирования видео (`Gate 0.45`), быстрый рендер графиков и подтверждённые пользователем `staged proposals` (принцип Human-in-the-Loop).
   - **Level 2 (Deep ReAct, до 3 шагов):** `app/agentic_engine.py` вызывает типизированные макро-инструменты только когда задачу нельзя решить быстрым шлюзом.
2. **Детерминированный планировщик вместо LLM-расписания:** алгоритмы в `app/planner.py` строят расписание по жёстким дедлайнам, учебным окнам и весам экзаменов; LLM не может напрямую менять БД или выдумывать выполненные часы.
3. **Недоверенный внешний контент и происхождение данных:** текст загруженных документов и писем маркируется происхождением (`app/provenance.py`, `app/privacy.py`) и передаётся модели отдельно от системных инструкций; доступ можно отозвать на уровне источника.
4. **Офлайн и гибридный режим:** один и тот же backend работает поверх `Supabase` на сервере и `SQLite / SQLCipher` на устройстве с протоколом двусторонней синхронизации (`app/sync.py`).

---

## 3. Полный технологический стек

Версии ниже приведены по `requirements.txt`, установленному `.venv`, `remotion_studio/package.json` и `app/ai_models.py`.

### 3.1. Backend, API и безопасность

| Технология | Версия / Реализация | Назначение |
|---|---|---|
| **Python** | 3.11+ (в рабочей среде `.venv` на Windows: CPython 3.12) | Основной язык backend и оркестрации |
| **FastAPI / Uvicorn** | `fastapi==0.141.1`, `uvicorn==0.52.1` | HTTP API, OpenAPI, ASGI-сервер |
| **Pydantic** | `pydantic==2.13.4` | Схемы данных, валидация webhook и structured outputs LLM |
| **HTTPX / HTTPcore** | `httpx==0.28.1`, `httpcore==1.0.9` | Асинхронные запросы к AI API, Telegram, B-Roll и внешним сервисам |
| **Auth & Crypto** | `PyJWT==2.15.0`, `cryptography==50.0.0` | JWT-проверка Supabase/Teams, AES-GCM шифрование OAuth-токенов |
| **Защита входа** | `BodyLimit`, `IngressGuard`, `app/ssrf_guard.py` | Ограничение размера/параллелизма тел запросов, rate limits, защита от SSRF |

### 3.2. Базы данных и синхронизация

| Компонент | Версия / Инструмент | Назначение |
|---|---|---|
| **Серверная БД** | PostgreSQL / Supabase (`psycopg==3.3.6`, `psycopg-pool==3.3.3`) | Многопользовательское хранение, RLS, Auth, Private Storage, `pgvector` |
| **Локальная БД** | SQLite / опционально `sqlcipher3-binary==0.6.0` (Linux) | Локальный/desktop/offline режим, кэш сессий и видео-стейта (`local.db`) |
| **Фоновая очередь** | `app/worker.py`, `app/queueing.py` | Durable jobs на БД (`FOR UPDATE SKIP LOCKED`, fast/compute потоки, lease/heartbeat) |
| **Sync Engine** | `app/sync.py`, `app/sync_preview_cache.py` | Outbox/inbox синхронизация устройств, CAS-версии, tombstones |

### 3.3. ИИ-модели, маршрутизация и голос (`app/ai_models.py`, `app/ai_router.py`)

Все модели вынесены в единый реестр `app/ai_models.py` и управляются роутером `FreeAIRouter` (`get_ai_router()`), поддерживающим 4 роли (`reasoning_code`, `creative`, `fast_nlu`, `vision`), общие межинстансные cooldowns и автоматические fallback-цепочки:

| Направление | Провайдер и модели по умолчанию | Назначение и резервирование |
|---|---|---|
| **Google Gemini (Text / Vision / Audio)** | `google-genai==3.6.1`, `gemini-2.5-flash` (primary/vision/audio), `gemini-3.5-flash-lite` (vision/audio fallback) | Сложное планирование, режиссура, Vision QA документов/видео, резерв STT |
| **Groq** | `openai/gpt-oss-120b` (reasoning/default), `qwen/qwen3.8-27b` (fast), `openai/gpt-oss-20b` (alt), `whisper-large-v3-turbo` (STT) | Быстрый NLU, диалоги, режиссура и распознавание голосовых сообщений |
| **Cerebras** | `gpt-oss-120b`, `qwen-3.8-27b` | Высокоскоростной текстовый fallback |
| **OpenRouter** | `inclusionai/ling-3.2-flash:free` (text), `google/gemma-3-27b-it:free` (vision) | Резервный контур текста и vision при исчерпании квот Google |
| **Локальные модели** | Ollama (`llama3.2:latest`), `llama.cpp`, `whisper.cpp`, eSpeak NG | Полностью автономный запуск на CPU/GPU без внешних облачных API |
| **TTS (Озвучка)** | `edge-tts==7.3.1` (`app/voice_tts.py`), `app/audio_engine.py` | Генерация таймингов и озвучки (RU/KK/EN) с FFmpeg-нормализацией |

### 3.4. Документы, математика, графика и веб-автоматизация

- **Парсинг и экспорт документов:** `pypdf==6.21.2`, `python-docx==1.2.0`, `python-pptx==1.0.2`, `openpyxl==3.1.5`, `reportlab==5.1.0`, `icalendar==7.3.0`, локальный Tesseract OCR (опционально).
- **Научные вычисления и рендер графики:** `numpy==2.5.4`, `scipy==1.18.1` (в т.ч. спектральный DSP-анализ музыки и SFX), `matplotlib==3.11.2`, `pillow==13.0.0`, `sympy==1.14.0` (проверка математических преобразований в `math_verifier.py`).
- **Медиа и браузерная автоматизация:** `playwright==1.65.2` (сбор стокового B-Roll с Mixkit/Coverr и мониторинг страниц в `web_watcher.py`), `imageio-ffmpeg==0.8.2` (FFmpeg wrapper в `app/ffmpeg_engine.py`).

### 3.5. Remotion Video Studio (`remotion_studio/`)

- **Рендер-движок:** Node.js + **Remotion `4.0.547`** (`remotion`, `@remotion/cli`, `@remotion/google-fonts`, `@remotion/media-utils`, `@remotion/motion-blur`, `@remotion/noise`, `@remotion/paths`, `@remotion/shapes`, `@remotion/three`, `@remotion/transitions`).
- **UI и анимации:** `react==19.0.0`, `react-dom==19.0.0`, `typescript==5.8.3`, `gsap==3.15.1`, `three==0.187.0`, `@react-three/fiber==9.8.2`, `lucide-react==1.84.0`, `zod==4.6.7`.
- **Качество кода:** `ruff==0.17.3` (линтинг/форматирование Python), `tsc --noEmit` (строгий TypeScript для сгенерированных сцен), `unittest` и `tools/check_backend.py`.

### 3.6. Опциональные профили (`requirements-*.txt`)

- **Desktop-приложение (`requirements-desktop.txt`):** `pywebview==6.2.1`, `keyring==25.7.0`, `pyinstaller==6.22.3`.
- **Локальное шифрование БД (`requirements-local-encryption.txt`):** `sqlcipher3-binary==0.6.0` (Linux x86_64).
- **Экспериментальный личный Telegram (`requirements-personal.txt`):** `Telethon==1.45.0`, `qrcode==8.2`, `keyring==25.7.0` (выключен по умолчанию, не связан с серверным ИИ).

---

## 4. Что уже реализовано в коде (Подробный разбор модулей)

### 4.1. Учебное ядро, извлечение и планирование
- **Задания и черновики (`app/tasks.py`, `app/source_message_proposal.py`, `app/extraction_uncertainty.py`, `app/continuation.py`):** извлечение кандидатов из разрешённых сообщений и документов, сохранение цитат (`provenance`), явное отделение жёсткого срока от личной оценки, защита от перезатирания неопределённости, отслеживание продолжений (`continuation`) для длинных документов (>8 заданий) и выявление смысловых дублей (`app/duplicates.py`).
- **Алгоритмический планер (`app/planner.py`, `app/calendar_window.py`):** распределение по дням/неделям с учётом часового пояса (IANA), учебных окон, занятых слотов и исключений дат; дробление на сессии до 45 минут; версионирование планов и перенос остатка между днями.
- **Учебные занятия (`app/study_sessions.py`, `app/learning.py`):** явный ручной учёт отработанного времени (1–480 минут) отдельно от оценки задачи, мягкая отмена записей и защита от повторных запросов (CAS).

### 4.2. Сократический тьютор, FSRS и Study Station
- **Сократический диалог (`app/socratic_tutor.py`, `app/socratic.py`, `app/math_verifier.py`):** пошаговый разбор задач (дано → законы/идея → вычисления и проверка `sympy` → итог) с кнопками подсказок, выхода из цикла (`escape hatch`) и контекстом текущей сессии (`app/session_context.py`).
- **Научное повторение FSRS (`app/fsrs.py`, `app/learning.py`, `app/mastery.py`):** реализация алгоритма FSRS v4/v5 (учёт стабильности и сложности памяти), журнал ошибок, карточки самооценки и связь тем с задачами.
- **Study Station и версии материалов (`app/study_station.py`, `app/study_pack.py`, `app/study_versions.py`):** генерация конспектов, карточек и проверочных вопросов с серверной проверкой ответов и разделением инструкций задания от найденных фрагментов документов (`RAG`).

### 4.3. Фабрика учебных артефактов и научной визуализации
- **Учебники и конспекты 300 DPI (`app/textbook_engine.py`, `app/handbook_pipeline.py`, `app/html_pdf_renderer.py`, `app/latex_sanitizer.py`, `app/infographics.py`):** генерация академических PDF-конспектов 300 DPI с чистой LaTeX-вёрсткой, векторными выносками со стрелками и прогоном 3-этапного VLM-линтера (`app/visual_linter.py`, `app/visual_director.py`, `app/visual_orchestrator.py`).
- **Графики и диаграммы (`app/academic_plotter.py`, `app/diagram_runner.py`, `app/mindmap_viewer.py`):** построение физических/математических графиков через `matplotlib`, блок-схем и интерактивных ментальных карт.
- **Презентации и таблицы (`app/presentation_generator.py`, `app/sheets_generator.py`, `app/travel_module.py`):** создание 16:9 PPTX-презентаций, расчётных книг Excel (`.xlsx`) с живыми формулами (`SUM`, `AVG`, `COUNTIF`) и графиками, а также MCDA-матриц выбора вариантов (девайсы, билеты, отели, технологии).
- **Deep Research и экспорт (`app/research_engine.py`, `app/web_search.py`, `app/page_fetch.py`, `app/document_export.py`, `app/artifact_store.py`, `app/artifact_editor.py`):** глубокие обзоры с 5+ источниками и цитированием, версионированное хранилище артефактов и их редактирование.

### 4.4. Product Launch Video Engine v6.1 (`app/video_agent/` + `remotion_studio/`)
Полноценный генератор кинетических launch- и editorial-роликов (уровня Apple «Don't Blink», OpenAI kinetic teasers, Lottielab «Burp»), выделенный от старого учебного `video_orchestrator.py`:
- **Входной диалог (`app/video_agent/intake.py`):** анализ идеи, жёсткий лимит в 1 раунд уточняющих вопросов (`clarification_rounds <= 1`), авто-синтез тезисов, приём пользовательских фото/логотипов/видео и подтверждение `CreativePlan` перед рендером.
- **Stage 0 — Студийный аудио-сейф и Beat Map (`audio_vault.py`, `ingest_audio_vault.py`, `audio_engine.py`):** автоматический DSP-инжест 99Sounds SFX и отбор чистой музыки с помощью `scipy` и Gemini Audio QA, извлечение BPM, `beat_frames`, `bar_frames` и `breath_gaps` (провал музыки до `-28 dB` перед главным раскрытием продукта).
- **Stage 1 — Free-Form Director (`director.py`, `creative_matrix.py`, `reference_analyzer.py`):** проектирование 8-актовой кинетической хореографии (22–26 секунд) с **4 контрастными профилями** (`apple_kinetic_burp`, `openai_editorial_kinetic`, `metric_impact_launch`, `showcase_velocity_cut`), матрицей визуальных миров и памятью анти-повторов (`generation_memory.json`). Учтены blueprint-ограничения (`Shot Subdivision Guard` для шотов >4.5с), `verified_metrics`, пользовательский логотип/UI и запрет обрывов предлогов.
- **Stage 2 — Быстрый B-Roll Harvester (`broll_harvester.py`, `browser_harvester.py`):** параллельный префетч (`asyncio.gather`) по слотам через Pixabay Video (приоритет тира `medium` >=960px, отсев `>20–22 МБ`), fallback на Wikimedia Commons и Playwright (Mixkit/Coverr), неблокирующий FFmpeg-кроп (`asyncio.to_thread`, `ultrafast`, `timeout=35s`), проверка SHA-256 и URL-дедупликации, отсев статики (`motion_score < 1.2`), размытия (`Laplacian < 18.0`), чёрных кадров (`mean_luma < 14.0`) и VLM-фильтрация шаблонов.
- **Stage 3 — Библиотека 14 примитивов и Bespoke TSX Codegen (`remotion_studio/src/kit/`, `scene_coder.py`):** генерация уникальных `Scene01..SceneNN.tsx` + `Composition.tsx` с авто-проверкой статическим линтером и `tsc --noEmit` (с self-heal). В `kit/kinetic/` реализованы 14 примитивов: `StaccatoBeatFlash`, `SlotMachineWordRoll`, `WordKickSwap`, `ZDepthSlamIn`, `ZDepthFlyThrough`, `InlineObjectPop`, `KineticEchoStack`, `MaskedWipeInvert`, `TrackingSnapResolve`, `KineticBrollOverlay`, `PunchLockupFinale` плюс 3 продуктовых (`MetricCounterPunch`, `ProductFrameTilt`, `LogoLockupFinale`). Полная адаптация под `16:9`, `9:16` (`1080x1920`) и `1:1`, WCAG-контраст акцентов (`color.ts`), Audio-Text Event Lock (`from = event_frame - peak_offset_frames`) и ducking музыки (`0.28x`) при `with_voiceover`.
- **Stage 4 — Batch Stills HTTP Server, Motion + Vision QA и Render (`batch_stills.mjs`, `renderer.py`, `pipeline.py`):** однобраузерный рендер 16 probe-кадров через встроенный `node:http` сервер (`~33–82s` вместо 17 пересборок Webpack), проверка покадровой динамики (включая центральную полосу в `9:16`), калиброванный Vision QA с детерминированным фиксером (`apply_deterministic_kinetic_qa_fix`), сериализация рендера семафором и автоочистка временных бандлов.
- **Telegram UX v6.1 (`run_telegram_bot.py`, `brain_orchestrator.py`):** приём лого/скринов/видео прямо в активной сессии, живой статус-прогресс по кнопке `🚀 Запустить рендер`, сохранение манифеста в `video_last_renders`, кнопка `✏️ Править сцену` и **Gate 0.45** (`patch_rendered_video_scene`) для быстрой правки отдельной сцены текстовой командой.

### 4.5. Устойчивый AI Router (`app/ai_router.py`, `app/ai_models.py`)
- Общие межинстансные cooldowns с парсингом `Retry-After`, экспоненциальным backoff (`45s → 90s → 180s`) и 15-минутной блокировкой (`900s`) при `401/402/403`.
- Переиспользуемый loop-safe пул `httpx.AsyncClient` (`WeakKeyDictionary`), приоритет провайдеров с нативной `json_schema` + 1-шаговый авто-ремонт JSON, каскад Vision (`Gemini → Gemini Fallback → OpenRouter`), fallback STT (`Groq Whisper → Gemini Audio`), чанкинг длинного TTS и телеметрия токенов/латентности (`get_usage_summary()`).

### 4.6. Проактивность, интеграции и каналы связи
- **Каналы (`run_telegram_bot.py`, `app/api_hooks.py`, `app/miniapp.py`, `app/api_telegram_business.py`):** Telegram-бот (inline UI, редактирование статусов на месте, голосовые, фото, документы, видео), Telegram Mini App и Business-события, вебхуки WhatsApp Cloud API и Microsoft Teams Bot Connector.
- **Проактивность (`app/followup_engine.py`, `app/proactive_agent.py`):** утренний брифинг с учётом FSRS и свободных окон, вечерний рефлексивный дайджест с безопасным переносом хвостов, `quiet_hours`.
- **OAuth Hub и календари (`app/auth_hub.py`, `app/google_connector.py`, `app/notion_github_connector.py`, `app/calendar_graph.py`):** PKCE OAuth 2.0, шифрование токенов, импорт ICS, интеграция с Microsoft Graph / Google Calendar / Docs / Gmail / Notion / GitHub (на уровне адаптеров и маршрутов).
- **Web Watcher (`app/web_watcher.py`):** Playwright-мониторинг расписаний и учебных страниц с контролем изменений и уведомлениями в Telegram.
- **Voice Tutor Live и Новости (`app/voice_tutor.py`, `app/api_voice.py`, `app/news.py`, `app/api_news.py`):** голосовые тьютор-сессии с прерыванием (barge-in) и курируемые учебные новости/дайджесты.

### 4.7. Приватность, безопасность и эксплуатационная надёжность
- **Приватность (`app/privacy.py`, `app/provenance.py`, `app/storage_audit.py`):** списки разрешённых каналов (`allowlist`), отзыв доступа на уровне документа/источника, удаление аккаунта с отложенной очисткой (`tools/deletion_*_lab.py`), песочница парсинга документов (`KNOWLY_PARSER_SANDBOX`).
- **Надёжность (`app/worker.py`, `app/worker_health.py`, `app/recovery.py`, `app/db_policy.py`):** многопроцессный worker с разделением очередей, корректной обработкой `SIGTERM`, оценкой состояния `/ready` и резервированием квот (`app/limits.py`).

---

## 5. API-карта и структура репозитория

### 5.1. Подключённые FastAPI-роутеры (`app/main.py`)

| Модуль роутера | Префикс / Маршруты | Назначение |
|---|---|---|
| `app/main.py` | `/health`, `/ready`, `/api/chat`, `/api/chat/proposals/{id}/apply` | Системные пробы, единая точка Brain Orchestrator, подтверждение staged-предложений |
| `app/api_core.py` | Корень (`/`), задачи, источники, файлы, RAG, профиль | Основное ядро задач, документов и поиска |
| `app/api_plans.py` | Планы, расписание, сессии, ревизии | Генерация и версии расписаний |
| `app/api_learning.py` | Предметы, темы, Study Station, FSRS, карточки | Учебная модель и тренажёры |
| `app/api_review.py` | `/api/learning` | Расширенные сценарии проверки и повторения |
| `app/api_voice.py` | `/api/voice` | Realtime / голосовые сессии тьютора |
| `app/api_news.py` | News endpoints | Курируемые учебные дайджесты и новости |
| `app/api_calendar.py` | `/api/calendar` | ICS-импорт, MS Graph OAuth/delta и окна расписания |
| `app/api_auth_hub.py` | `/api/auth` | OAuth 2.0 PKCE для внешних коннекторов |
| `app/api_web_watcher.py` | `/api/watcher` | Цели мониторинга страниц через Playwright |
| `app/api_hooks.py` | `/hooks/*` | Входящие webhook Telegram, WhatsApp, Teams |
| `app/api_telegram_business.py` | `/api/telegram-business` | Привязка и события Telegram Business |
| `app/api_personal.py` | `/api/personal/telegram` | Локальный изолированный эксперимент (выключен по умолчанию) |
| `app/api_runtime.py` | `/api/runtime` | Диагностика локального/desktop runtime |
| `app/api_sync.py` | `/api/sync` | Протокол синхронизации устройств (`/push`, `/pull`) |
| `app/miniapp.py` | Telegram Mini App | Веб-интерфейс внутри Telegram |

### 5.2. Дерево ключевых директорий

```text
knowly/
├── main.py                         # Точка входа ASGI (экспорт app для uvicorn)
├── run_telegram_bot.py             # Long-polling runner тестового Telegram-бота
├── requirements*.txt               # Основные и опциональные (desktop, encryption, personal) зависимости
├── AGENTS.md                       # Протокол синхронизации агентов и Live Handoff Ledger
├── app/
│   ├── main.py                     # FastAPI приложение, BodyLimit/IngressGuard, /api/chat
│   ├── brain_orchestrator.py       # Tiered Brain (Reflex Gate -> Шлюзы -> ReAct -> Video Post-Edit)
│   ├── agentic_engine.py           # Level 2 ReAct-движок и 13 макро-инструментов
│   ├── ai_models.py / ai_router.py # Реестр моделей и отказоустойчивый AI Router
│   ├── planner.py / tasks.py / fsrs.py / socratic_tutor.py / study_station.py
│   ├── textbook_engine.py / presentation_generator.py / sheets_generator.py / research_engine.py
│   ├── worker.py / sync.py / db.py / db_pool.py / privacy.py
│   └── video_agent/                # Video Engine v6.1 (intake, director, broll_harvester,
│                                   # audio_vault, audio_engine, scene_coder, renderer, pipeline)
├── remotion_studio/                # TypeScript / Remotion 4.0.547 студия
│   ├── scripts/batch_stills.mjs    # Однобраузерный HTTP-рендерер probe-кадров
│   └── src/kit/kinetic/            # 14 кинетических и продуктовых TSX-примитивов
├── tools/                          # 45 скриптов оценки, проверок (`check_backend.py`) и пилота
├── tests/                          # 258 тестовых модулей (`unittest`)
└── docs/                           # Документация архитектуры, API (`openapi.json`) и обзоров
```

---

## 6. Текущие ограничения и честный статус готовности

1. **Не production-ready для широкого запуска:** основной web-frontend ведётся в отдельном репозитории; текущая версия предназначена для закрытого тестирования и доводки пайплайнов.
2. **Незавершённые серверные миграции и клиентские проверки:**
   - Миграция версий учебных наборов (`docs/STUDY_VERSIONS.md`) и часть голосовых настроек подготовлены в коде, но требуют применения на действующей Supabase.
   - Приёмка на телефоне (`Galaxy A51` / `docs/PHONE.md`) отложена до этапа «Общая проверка».
3. **Внешние аккаунты и границы каналов:**
   - Наличие адаптеров WhatsApp Cloud API, Microsoft Teams, Google/Notion/GitHub OAuth и YouTube не означает их живой регистрации и прохождения внешней приёмки.
   - Личные Telegram- и WhatsApp-чаты не подключены к серверному ИИ; локальный QR-эксперимент отключён по умолчанию.
4. **Технические ограничения и тестовый долг:**
   - Синхронный process-local пул PostgreSQL требует нагрузочного профилирования и перевода критичных путей в async-драйвер перед масштабированием (задача `F10`).
   - В расширенном прогоне тестов после рефакторинга `ai_router` зафиксированы 2 предсуществующих падения в `tests/test_context_and_memory.py` и `tests/test_adaptive_intelligence.py` (вне зоны видео-движка и роутера).
   - В корне репозитория накопились временные отладочные файлы (`UsersilskaAppDataLocalTemptmp*.png`, `*.png` / пробные PDF), которые следует вычистить при финализации ветки.

---

## 7. Дорожная карта и планы развития

Дальнейшая работа делится на 3 чётких горизонта — от доводки текущей ветки до продуктового пилота (подробнее этапы `Gates A–D` описаны в `docs/reviews/DEVELOPMENT-PLAN-2026-10-26.md`).

### 7.1. Ближайший этап (текущая ветка `feat/adaptive-canva-latex-presentations`)
1. **Живая приёмка Video Engine v6.1 в `@knowlytesting_bot`:** проверить полный пользовательский цикл в Telegram — загрузку своего логотипа и скриншота/видео UI, живой прогресс рендера по кнопке, форматы `16:9` и `9:16`, опциональный режим `with_voiceover`, кнопку `✏️ Править сцену` и правку сцен голосом/текстом.
2. **Полная стабилизация ветки перед merge в `main`:**
   - прогнать `python -m tools.check_backend`;
   - починить 2 старых падения в `tests/test_context_and_memory.py` и `tests/test_adaptive_intelligence.py`;
   - убрать временный мусор в корне репозитория (не затрагивая рабочий код и `assets_vault/`) и влить ветку.

### 7.2. Среднесрочные инженерные ворота (Gates A–D)
- **Gate A — Приватность и целостность (`F01–F07`, `F12`):** довести сквозное наследование `origins` на уровне связей «много-ко-многим», проверять политику доступа непосредственно перед любыми AI-вызовами и отправкой исходящих сообщений, закрыть синхронизацию прав/отзывов (`tombstones`, CAS-монотонность).
- **Gate B — Точность парсеров и извлечения (`F08–F09`, `F14–F15`):** собрать корпус минимум из 200 реальных размеченных примеров (`RU / KK / EN`), закрыть учёт расходов embeddings и добиться целевых метрик (precision кандидатов `>= 95%`, recall `>= 90%`, точность дедлайнов `>= 98%`).
- **Gate C — Цельный пользовательский цикл:** состыковать API Knowly с основным frontend-клиентом без заглушек, упростить guided onboarding собственного бота (BYOB), применить отложенные миграции в Supabase.
- **Gate D — Производительность и эксплуатация (`F10–F11`, `F13`):** развернуть стабильный публичный HTTPS-контур и постоянный worker, добавить bounded queues с разделением очередей, JWKS single-flight для Teams, алерты, drill-проверку backup/restore и живую приёмку на телефоне.

### 7.3. Долгосрочный этап (Учебно-продуктовый пилот, Этапы 5–6)
1. **Трассируемость и оценка обучения:** связать утверждения Study Station с конкретными ревизиями/локаторами фрагментов (`RAG`) и провести отложенную проверку реального учебного эффекта.
2. **Закрытый пилот (10–20 взрослых студентов, 2–4 недели):** замерить повторное возвращение без напоминаний, реальную экономию времени по сравнению с ручным ведением дедлайнов и готовность платить за ценность, прежде чем открывать публичный запуск и расширять число интеграций.
