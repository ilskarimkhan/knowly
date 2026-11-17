# План реализации: Двухуровневый гибридный мозг (Tiered Orchestrator Brain)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Реализовать двухуровневый гибридный оркестратор («мозг» агента), сочетающий сверхбыстрый семантический Reflex Gate (<200 мс) и многошаговый ReAct Tool-Calling для сложных задач, заменив хрупкую маршрутизацию на регулярках единым фасадом для Telegram и REST API.

**Architecture:** Единая точка входа `app/brain_orchestrator.py` вызывает быстрый семантический классификатор `app/reflex_gate.py` (Уровень 1: Groq Llama 3.3 70B / Gemini Flash через Pydantic JSON Schema). Простые запросы, Сократический тьютор и прямые команды обслуживаются мгновенно; комплексные составные запросы направляются в `app/agentic_engine.py` (Уровень 2: ReAct Tool-Calling). Безопасные действия выполняются сразу, а любые мутации расписания формируют интерактивные предложения (Proposals) с кнопкой подтверждения.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, Groq API (Llama 3.3 70B), Google AI Studio (Gemini 2.5 Flash), Matplotlib/Pillow (300 DPI), openpyxl, Playwright, SQLite/Supabase.

**Spec:** [docs/superpowers/specs/2026-11-17-tiered-orchestrator-brain-design.md](file:///c:/Users/ilska/Downloads/knowly/docs/superpowers/specs/2026-11-17-tiered-orchestrator-brain-design.md)

## Global Constraints
- Никаких задержек на простых репликах: Reflex Gate должен укладываться в < 250 мс на 95% запросов.
- Полная отказоустойчивость: при сетевых сбоях или таймаутах внешних LLM происходит мягкий откат на локальные детерминированные правила без падения сервиса.
- 100% обратная совместимость с очередью задач Telegram (`app/worker.py`) и REST API (`/api/chat`).
- Все создаваемые файлы должны проходить проверку `ruff check` и `ruff format`.

## Review Focus
1. Опечатки и неформальный сленг в запросе (*«нарисуй поезд побыстрее красным»*): Reflex Gate обязан точно извлечь `entity="поезд"`, `color="#DC2626"`.
2. Потеря контекста анафор (*«на том фото»*, *«к нему»*): базовая сущность восстанавливается из `session_context`.
3. Зацикливание ReAct-агента: жёсткий лимит максимум в 3 шага размышления.
4. Отбрасывание бинарных медиа-артефактов: `OrchestratorResult` обязан сохранять сгенерированные PNG и XLSX байты.
5. Превышение квот/429 от провайдеров: автоматическое переключение ролей моделей в `FreeAIRouter`.

---

### Task 1: Структурный семантический классификатор (Reflex Gate)

**Files:**
- Create: `app/reflex_gate.py`
- Test: `tests/test_reflex_gate.py`

- [ ] **Step 1: Написать провальные тесты в `tests/test_reflex_gate.py`**
  - Тест 1: Классификация простого приветствия/вопроса как `IntentType.CHAT`.
  - Тест 2: Классификация задачи по физике как `IntentType.SOCRATIC_STEP`.
  - Тест 3: Классификация запроса на иллюстрацию (*«нарисуй синий вагон поезда»*) как `IntentType.GENERATE_VISUAL` с `entity="поезд"`.
  - Тест 4: Разрешение анафор (*«сделай его красным на этом фото»*) как `IntentType.MODIFY_VISUAL` с сохранением `entity` из контекста.
  - Тест 5: Офлайн/таймаут-фоллбэк на детерминированные правила при сбое LLM.

- [ ] **Step 2: Запустить тесты и убедиться, что они падают**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_reflex_gate.py`.

- [ ] **Step 3: Реализовать `app/reflex_gate.py`**
  - Описать Pydantic-модели: `IntentType`, `StructuredIntent`.
  - Реализовать функцию `classify_intent_fast(user_text, recent_context="", timeout_ms=250) -> StructuredIntent`.
  - Использовать Structured Output через `FreeAIRouter` (роль `fast_nlu`: Groq Llama 3.3 70B / Gemini Flash).
  - Встроить быстрый локальный эвристический фоллбэк на базе нормализации текста и regex, если API недоступен или превышен таймаут.

- [ ] **Step 4: Прогнать тесты и убедиться в успешном прохождении**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_reflex_gate.py`.

- [ ] **Step 5: Зафиксировать изменения в git**
  - Коммит: `[Gemini] feat(brain): implement fast semantic reflex gate with structured intent extraction`.

---

### Task 2: Агентный ReAct-движок и реестр макро-инструментов

**Files:**
- Create: `app/agentic_engine.py`
- Test: `tests/test_agentic_engine.py`

- [ ] **Step 1: Написать тесты для ReAct-движка в `tests/test_agentic_engine.py`**
  - Тест 1: Регистрация макро-инструментов (`research_topic`, `render_textbook_infographic`, `web_watch_target`, `compare_options_mcda`, `stage_task_proposal`).
  - Тест 2: Выполнение одношагового инструмента с возвратом текста и медиа-артефакта.
  - Тест 3: Выполнение 2-шаговой цепочки (например, поиск данных $\to$ формирование предложения в расписание).
  - Тест 4: Защита от превышения лимита шагов (max 3 шага).
  - Тест 5: Staging мутаций в предложения (`Proposal`) с кнопками `[✅ Подтвердить]`.

- [ ] **Step 2: Запустить тесты и убедиться, что они падают**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_agentic_engine.py`.

- [ ] **Step 3: Реализовать `app/agentic_engine.py`**
  - Определить базовые классы: `AgentTool`, `ToolCall`, `ToolResult`, `AgenticEnvelope`.
  - Зарегистрировать макро-адаптеры к существующим модулям Knowly:
    - `research_topic` $\to$ вызов `app/research_engine.py`.
    - `render_textbook_infographic` $\to$ вызов `app/textbook_engine.py` / `app/infographics.py`.
    - `web_watch_target` $\to$ вызов `app/web_watcher.py:create_watch_target`.
    - `compare_options_mcda` $\to$ вызов `app/travel_module.py`.
    - `stage_task_proposal` $\to$ формирование драфта задачи с подтверждением.
  - Реализовать ReAct-цикл: вызов Reasoning LLM (Gemini 2.5 Flash / Groq GPT-OSS) с перехватом Function Calls и возвратом финального синтезированного ответа с медиа-вложениями.

- [ ] **Step 4: Прогнать тесты и убедиться в успехе**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_agentic_engine.py`.

- [ ] **Step 5: Зафиксировать изменения в git**
  - Коммит: `[Gemini] feat(brain): implement react agentic engine with macro-tools and proposal staging`.

---

### Task 3: Единый фасад оркестратора (Brain Orchestrator)

**Files:**
- Create: `app/brain_orchestrator.py`
- Test: `tests/test_brain_orchestrator.py`

- [ ] **Step 1: Написать тесты для оркестратора в `tests/test_brain_orchestrator.py`**
  - Тест 1: Быстрый путь (Level 1 Fast-Path) для Сократовского диалога (`socratic_step`) без вызова ReAct.
  - Тест 2: Быстрый путь для одиночной генерации схемы (возврат `photo_bytes`).
  - Тест 3: Маршрутизация комплексного запроса на Уровень 2 (ReAct).
  - Тест 4: Сохранение контекста и регистрация артефактов в `session_context.py`.
  - Тест 5: Контракт `OrchestratorResult` (текст, кнопки, медиа).

- [ ] **Step 2: Запустить тесты и убедиться, что они падают**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_brain_orchestrator.py`.

- [ ] **Step 3: Реализовать `app/brain_orchestrator.py`**
  - Структура `OrchestratorResult`.
  - Главная функция `async def process_user_request(text: str, user_id: str, channel: str = "telegram", session_ctx: dict | None = None) -> OrchestratorResult`.
  - Связка: вызов `classify_intent_fast` $\to$ если `requires_agentic_loop=False` — мгновенный вызов обработчика / генератора $\to$ если `True` — передача в `agentic_engine`.
  - Автоматическая регистрация активных визуалов/документов в `app/session_context.py`.

- [ ] **Step 4: Прогнать тесты и убедиться в успехе**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_brain_orchestrator.py`.

- [ ] **Step 5: Зафиксировать изменения в git**
  - Коммит: `[Gemini] feat(brain): implement unified brain orchestrator facade for fast and agentic paths`.

---

### Task 4: Интеграция единого фасада в воркер Telegram и REST API

**Files:**
- Modify: `app/worker.py` (обработка входящих сообщений Telegram)
- Modify: `app/main.py` (эндпоинт `/api/chat`)
- Test: `tests/test_tiered_integration.py`

- [ ] **Step 1: Написать сквозные интеграционные тесты в `tests/test_tiered_integration.py`**
  - Проверка отправки сообщения в воркер Telegram с получением `OrchestratorResult`.
  - Проверка вызова эндпоинта `/api/chat` с получением унифицированного JSON-ответа.
  - Проверка работы инлайн-кнопок и колбэков.

- [ ] **Step 2: Интегрировать `brain_orchestrator` в `app/worker.py`**
  - Заменить устаревший каскад `parse_task_intent` вызовом `brain_orchestrator.process_user_request`.
  - Конвертировать `OrchestratorResult` в элементы очереди ответов Telegram (`send_telegram_photo`, `send_telegram_document`, `reply_markup`).

- [ ] **Step 3: Интегрировать `brain_orchestrator` в `app/main.py` (`/api/chat`)**
  - Использовать `brain_orchestrator` в теле обработчика роута `/api/chat`.

- [ ] **Step 4: Прогнать интеграционные тесты**
  - Запуск: `.\.venv\Scripts\python.exe -m unittest tests/test_tiered_integration.py`.

- [ ] **Step 5: Зафиксировать изменения в git**
  - Коммит: `[Gemini] feat(ingress): wire unified brain orchestrator into telegram worker and rest api`.

---

### Task 5: Полный прогон регрессионной сюиты и Quality Gates

**Files:**
- Modify: `AGENTS.md` (обновление журнала эстафеты)

- [ ] **Step 1: Запустить линтер и проверку форматирования**
  - `.\.venv\Scripts\python.exe -m ruff check app/ tests/`
  - `.\.venv\Scripts\python.exe -m ruff format app/ tests/`

- [ ] **Step 2: Запустить сквозную проверку бэкенда**
  - `.\.venv\Scripts\python.exe -m tools.check_backend`
  - Убедиться, что контракт OpenAPI и тесты проходят без ошибок.

- [ ] **Step 3: Обновить `AGENTS.md` и сделать финальный коммит**
  - Коммит: `[Gemini] chore: quality gates verification for tiered orchestrator brain`.
