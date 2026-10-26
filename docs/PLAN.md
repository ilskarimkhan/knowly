# Архитектура и следующий план Knowly

Актуальный приоритетный backlog после независимого review:
[план от 26.10.2026](reviews/DEVELOPMENT-PLAN-2026-10-26.md).
Ниже сохранена архитектурная дорожная карта; её будущие направления не означают
готовности соответствующих функций к публичному запуску.

## Решение

Модульный FastAPI API, отдельный durable worker, Supabase PostgreSQL/Auth/Storage и pgvector. Провайдеры AI вызываются напрямую через typed adapters: Groq для извлечения/быстрых диалогов, Gemini для vision/учебных материалов/embeddings. Модель задаётся окружением. Отдельный frontend работает через Bearer + OpenAPI.

```mermaid
flowchart LR
  S[Telegram / WhatsApp / Teams] --> H[Webhook authentication]
  H --> A[Allowed channel / private chat binding]
  A --> J[Transactional jobs]
  J --> W[Worker: download / parse / extract]
  W --> T[Candidate tasks: user review]
  T --> P[Deterministic planner]
  P --> V[Versioned plans]
  V --> F[Separate frontend]
  F --> C[Agent proposals]
  C --> X[Validate / confirm / atomic apply]
  X --> P
  W --> K[Private documents / chunks / vectors]
  K --> R[Study Station / DOCX / PPTX]
  R --> F
```

## Реализованная контрольная точка

См. `FEATURES.md` для точной границы каждой функции. Основной цикл, код подключения внешних API, миграция и инструкции подготовлены. Изменения записываются в revision feed; stale plans пересчитываются watcher-ом. LLM не выбирает интервалы напрямую и не получает право произвольно менять БД. Команды агента создают проверяемое предложение; неизменённая revision — условие применения.

Не используем микросервисы, произвольное выполнение кода моделью и QR-сессии WhatsApp на этом этапе. Эти решения добавили бы эксплуатационную сложность без проверки основного продукта.

## Ближайшие этапы

1. **Настройка Supabase + Telegram, затем live smoke.** Выполнить `SETUP.md`; два test users, отдельная группа, файл и редактирование сообщения. Проверить цепочку source→candidate→confirmation→saved plan→Study Station. Проверить отозванный доступ и удаление данных. После этого подключать второй мессенджер.
2. **Усиление ядра.** Async DB pool, структурированные response models, task CRUD, versioned study packs, task reservations между днями, дробление длительных задач, ручные исправления extraction, тарифные source/history limits, cost ledger, retention/account deletion, error monitoring и restore drill. SLO для API измерять отдельно от INP/LCP фронтенда.
3. **Качество извлечения и обучения.** Golden-набор сообщений ru/kk/en, относительные/неоднозначные даты, несколько задач на сообщение, сверка teacher edits и удалений, citations на chunks и доказательство поддержки ответов источниками. Уведомления должны иметь provenance, confidence и возможность исправить ошибку.
4. **Учебная модель.** Subjects/topics CRUD, журнал ошибок, адаптивный выбор задач, откалиброванная spaced repetition (например, FSRS после выбора и проверки библиотеки), mindmap и mastery. Не выдавать непроверенную формулу удержания за точную оценку знаний.
5. **Расписание и наблюдение.** Импорт календаря ICS/Graph Calendar по отдельному consent; revisions/delta tokens; пропущенные events и delete reconciliation; уведомления с quiet hours и opt-in. Сохранение выполненных шагов и пользовательских ручных правок при перепланировании.
6. **Preview.** Изолированный LibreOffice/conversion worker → приватный PDF и slide thumbnails; загрузка оригинала, конвертация и видимое состояние failed/ready. Frontend: fullscreen, page navigation, zoom, доступность клавиатуры. Native JSON остаётся быстрым доступным текстовым представлением.
7. **Voice tutor.** Аутентифицированная realtime session с контекстом конкретной задачи и источников. STT ru/kk/en → Socratic response → streaming TTS; barge-in, cancellation, max duration/cost, consent на голос и политика хранения аудио. Сначала текстовый педагогический benchmark, потом голос. Нельзя обещать настоящую голосовую сессию без этих компонентов.
8. **Новости.** Только разрешённые RSS/API источники, URL/publication provenance, дедупликация и права на изображения/контент. Summary/exam relevance как отдельные jobs, трёхслайдовый typed schema; subject ranking и пагинация. Не генерировать вымышленные ссылки/новости. Это отдельный продуктовый эксперимент после учебного цикла.

## Приёмка внешней интеграции

Настроенный ключ не равен подключённому аккаунту, а mock transport не равен live проверке. Для каждого провайдера нужны: webhook challenge/signature, реальный входящий event, разрешённый и запрещённый канал, повтор события, ошибка/429, истёкший токен, восстановление worker и отзыв доступа. Для Telegram/WhatsApp/Teams агентный чат проверяется отдельно от чтения учебных источников.

Разработку можно продолжать по этому плану без изменения фронтенда. До настройки аккаунтов весь проверяемый код сохраняется в репозитории; состояние внешних сервисов явно отражается в `/api/capabilities` и документации.


## Выполнено в 0.3

Локальная/гибридная архитектура реализована: [LOCAL.md](LOCAL.md). Supabase — каноническая серверная БД, подключённая в телефонном пилоте. Desktop CPU/GPU adapters, OCR/STT/TTS, автономный viewer, cloud policy и sync protocol уже в коде; живая проверка моделей/ускорителей и внешних аккаунтов остаётся отдельной задачей.


## Контрольная точка усиления ядра 26.10.2026

Выполненные исправления и текущие границы: [CORE_STATUS.md](CORE_STATUS.md).
Телефон больше не требует отдельных сессий API/worker при каждом обновлении:
[PHONE.md](PHONE.md). CI сам проверяет каждый push. Старый список ближайших этапов
выше отражает направления продукта; резервирование сессий, исправления extraction,
квоты/cost ledger, удаление аккаунта и отзыв исторического контекста уже в коде.
Реальная точность модели, внешние аккаунты, автономный голос, новости и billing
остаются самостоятельными этапами и не считаются готовыми только по наличию адаптера.
