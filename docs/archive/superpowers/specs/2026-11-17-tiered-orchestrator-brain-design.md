# Дизайн-документ: Двухуровневый гибридный мозг и координация моделей (Tiered Orchestrator Brain)

> **Статус:** Реализовано и верифицировано (Implemented)  
> **Дата:** 2026-11-17  
> **Автор:** Google Gemini  
> **Проект:** Knowly — Персональный учебный агент  

---

## 1. Контекст и мотивация (Intent & The Why)

Текущая архитектура обработки запросов в Knowly опирается на каскад длинных регулярных выражений (`re.match` в `app/chat_actions.py`), а выбор моделей в `app/ai_router.py` сводится к простому перебору списка провайдеров при ошибках 429/500.

**Проблемы текущей схемы:**
1. **Хрупкость NLU:** Пользователи формулируют мысли свободно (*«глянь расписание и нарисуй поезд побыстрее»*, *«а давай перекрасим его в красный и добавим силу трения»*). Регулярные выражения периодически ошибаются на сленге, сложных склонениях или смешанных интентах.
2. **Линейность:** Агент может выполнить только одно зашитое действие за шаг. Невозможно выполнить составной запрос (например, *«найди изменения в расписании, добавь задачу на завтра и подготовь конспект по кинематике»*).
3. **Отсутствие специализации моделей:** Один и тот же провайдер дергается для простого чата, для сложной генерации Matplotlib-кода и для рассуждений.

**Цель:** Создать двухуровневый мозг (Tiered Orchestrator), сочетающий сверхбыстрый отклик на типовые запросы (<200 мс) и мощный ReAct-движок для многошаговых агентных задач с четкой специализацией LLM под типы задач.

---

## 2. Цели, не-цели и анти-цели

### Цели (Goals):
- **Уровень 1 (Reflex Gate):** Сверхбыстрый семантический классификатор интентов на базе Llama 3.3 70B (Groq) / Gemini Flash через Structured Outputs (Pydantic-схема, 100–200 мс). Распознает интент, объект, параметры, цвет, анафоры и контекстные отсылки.
- **Уровень 2 (ReAct Agentic Engine):** Агентный цикл (Thought $\to$ Action $\to$ Observation $\to$ Answer) с типизированным Function Calling для составных задач.
- **Специализация моделей (Model Matrix):**
  - *Reflex & Fast Chat:* Groq Llama 3.3 70B / Cerebras (экстремальная скорость).
  - *Reasoning, Physics, Code:* Gemini 2.5 Flash / Groq GPT-OSS 120B.
  - *VLM (Vision):* Gemini 2.5 Flash / Cloudflare Workers AI.
- **Отказоустойчивость (Self-Healing Fallback):** Если все внешние LLM-провайдеры недоступны или дают таймаут, система мгновенно переходит на детерминированные локальные правила без падения сервера.
- **Сохранение контрактов:** 100% обратная совместимость с существующими роутами FastAPI, воркером Telegram и схемой базы данных.

### Не-цели (Non-Goals):
- Замена веб-фронтенда или UI Telegram Mini App (фокус исключительно на «мозге» и бэкенде).
- Обучение собственных нейросетей (используются передовые inference API).

### Анти-цели (Anti-Goals):
- **Никаких задержек на простых репликах:** Пользователь не должен ждать 3–5 секунд ответа на «Привет», шаг Сократовского диалога или прямой запрос схемы.
- **Никаких галлюцинаций инструментов:** Запрет вызова незарегистрированных или небезопасных системных функций.

---

## 3. Рассмотренные альтернативы и модель согласования действий

1. **Вариант 1: Только семантический NLU-роутер.** Заменяет регулярки на Structured Output, но оставляет линейную схему «1 запрос = 1 действие». *Отклонён:* ограничивает будущее развитие автономного агента.
2. **Вариант 2: Чистый ReAct-агент на каждый запрос.** Любое сообщение прогоняется через многошаговый Tool-Calling. *Отклонён:* неприемлемо высокий latency (2–4 сек) для Telegram-диалога и перерасход токенов на тривиальные фразы.
3. **Вариант 3: Двухуровневый гибридный мозг (Tiered Orchestrator) с политикой безопасных действий — ВЫБРАН.** 
   - 80-90% запросов (простые команды, быстрый чат, сократические шаги, прямые задачи) обслуживаются Уровнем 1 за 150 мс.
   - Сложные многошаговые или аналитические запросы направляются на Уровень 2 с вызовом цепочки инструментов.
   - **Политика выполнения действий (Hybrid Human-in-the-Loop):**
     - *Чтение и генерация (Read & Render):* ресерч, генерация 300 DPI иллюстраций, создание расчётных таблиц XLSX и презентаций выполняются сразу.
     - *Мутации и внешние сервисы (Write & External):* добавление/изменение задач в расписании, синхронизация с Google Calendar, экспорт в Notion и мониторинг страниц формируют интерактивную карточку-предложение с кнопками `[✅ Подтвердить]` и `[✏️ Изменить]` в строгом соответствии с политикой приватности Knowly.

---

## 4. Архитектура и компоненты

```mermaid
flowchart TD
    UserQuery["Сообщение пользователя (Telegram / REST API)"] --> OrchestratorFacade["Единый фасад: app/brain_orchestrator.py"]
    OrchestratorFacade --> ReflexGate["Уровень 1: Reflex Gate (150 мс, Groq Llama 3.3 / Gemini)"]
    ReflexGate -->|"Простой интент (chat, socratic, single_action)"| FastDispatch["Прямой быстрый ответ / Экшен"]
    ReflexGate -->|"Комплексный запрос (multi_step, research_and_plan)"| AgenticReAct["Уровень 2: ReAct Orchestrator (Tool-Calling)"]
    
    AgenticReAct --> Tool1["Macro: Research Engine"]
    AgenticReAct --> Tool2["Macro: Textbook 300 DPI Engine"]
    AgenticReAct --> Tool3["Macro: Web Watcher"]
    AgenticReAct --> Tool4["Macro: Travel MCDA Engine"]
    AgenticReAct --> Tool5["Macro: Proposal Stager (Tasks & Calendar)"]
    
    Tool1 --> Synthesizer["Синтез финального ответа"]
    Tool2 --> Synthesizer
    Tool3 --> Synthesizer
    Tool4 --> Synthesizer
    Tool5 --> Synthesizer
    
    FastDispatch --> Envelope["OrchestratorResult (text, reply_markup, media_bytes)"]
    Synthesizer --> Envelope
    Envelope --> IngressReturn["Отправка в Telegram Worker / REST API"]
```

### 4.1. Единый фасад `app/brain_orchestrator.py`
Служит единой точкой входа как для Telegram (`app/worker.py`), так и для веб/мобильного REST API (`app/main.py: /api/chat`), устраняя дублирование и рассинхронизацию логики:
```python
@dataclass
class OrchestratorResult:
    text: str
    reply_markup: dict[str, Any] | None = None
    photo_bytes: bytes | None = None
    file_bytes: bytes | None = None
    filename: str = ""
    format: str = "text"
    action_type: str = "chat"
    metadata: dict[str, Any] = field(default_factory=dict)
```

### 4.2. Модуль `app/reflex_gate.py`
Отвечает за моментальный структурный парсинг запроса пользователя:
```python
class IntentType(str, Enum):
    CHAT = "chat"
    SOCRATIC_STEP = "socratic_step"
    CREATE_TASK = "create_task"
    GENERATE_VISUAL = "generate_visual"
    MODIFY_VISUAL = "modify_visual"
    RESEARCH = "research"
    WATCH_WEB = "watch_web"
    TRAVEL_CHOICE = "travel_choice"
    COMPLEX_AGENTIC = "complex_agentic"

class StructuredIntent(BaseModel):
    intent: IntentType
    confidence: float
    entity: str = ""                # например, "поезд", "клетка"
    attributes: dict[str, Any] = {} # цвет, параметры, время
    is_modification: bool = False
    requires_agentic_loop: bool = False
    direct_reply: str = ""          # если модель может ответить сразу
```

### 4.3. Модуль `app/agentic_engine.py`
Реализует типизированный ReAct-цикл:
- Регистрация макро-инструментов через Pydantic-схемы.
- Лимит шагов рассуждений (максимум 3 шага во избежание задержек).
- Накопление медиа-артефактов в конверт `OrchestratorResult`.
- Безопасное формирование предложений (Proposals) для любых мутаций данных.

### 4.3. Обновление `app/ai_router.py`
Введение ролей моделей:
- `get_model_for_role(role: "fast_nlu" | "reasoning_code" | "vision")`
- Поддержка нативного JSON Schema / Tool Calling для Groq и Gemini.

---

## 5. План верификации и контрольные точки (Quality Gates)

1. **Скоростной тест (Latency SLA):**
   - Уровень 1 (Reflex Gate) должен возвращать типизированный интент < 300 мс на 95% запросов.
2. **Точность разрешения анафор:**
   - Запросы вроде *«сделай его красным на этом фото»* должны детерминированно классифицироваться как `MODIFY_VISUAL` с `entity="поезд"` и `color="#DC2626"`.
3. **Многошаговые цепочки:**
   - Запрос *«найди расписание сессии и добавь подготовку в календарь»* должен вызывать `watch_web` / `search` $\to$ затем `create_schedule_task`.
4. **Тестовое покрытие:**
   - Новый тестовый файл `tests/test_tiered_orchestrator.py` с покрытием:
     - Одиночные интенты через Reflex Gate.
     - Составные ReAct-цепочки.
     - Сбои провайдеров и graceful fallback на детерминированные правила.
