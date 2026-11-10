# Knowly Backend

[Полное описание продукта, текущего состояния, архитектуры и развития](docs/PROJECT_DESCRIPTION.ru.md)
включает различия между ботом, QR-сессией аккаунта и будущими действиями агента.

Knowly превращает разрешённые учебные сообщения и документы в задачи, расписание и учебные материалы. Этот репозиторий содержит API и отдельный worker. Фронтенд разрабатывается отдельно.

**Состояние: v0.3, backend закрытого пилота.** Supabase — основная серверная БД; схема [настроена через MCP](supabase/README.md), телефонный пилот подключён к Auth/PostgreSQL/Storage, Groq и Telegram. На устройстве доступны SQLite/SQLCipher, локальные Ollama/llama.cpp adapters, OCR, автономный viewer и явная синхронизация с конфликтами. WhatsApp, Teams, Gemini, реальные локальные модели и GPU требуют отдельной настройки и живой приёмки. Основной frontend разрабатывается отдельно. [Локальный запуск, CPU/GPU, desktop и sync](docs/LOCAL.md).

Закрытый телефонный пилот уже использует Supabase, Groq и Telegram. Запуск,
обновление и управление API/worker одной командой — [PHONE.md](docs/PHONE.md).
Проверки ядра и точные границы готовности — [CORE_STATUS.md](docs/CORE_STATUS.md).

Последний [critical review](docs/reviews/CRITICAL-2026-10-26.md) выявил
оставшиеся P1/P2 и пробелы оценки спроса. [План разработки](docs/reviews/DEVELOPMENT-PLAN-2026-10-26.md)
задаёт следующие gates; зелёные тесты не означают, что эти исправления уже сделаны.

## Возможности

- Allowlist до записи сообщения, идемпотентность, повторная проверка разрешений перед скачиванием/AI, зашифрованные credentials.
- Telegram: Bot API, сообщения/правки/документы, приватный чат с агентом через одноразовую привязку.
- Telegram UI: inline-меню без отправки текста от пользователя, открытие экранов без worker, обновление списков и карточек в том же сообщении, подтверждение/отмена, завершение/возврат задач, разрешения Groq на час и отзыв в чате. После обновления API и worker отправьте `/menu` боту: старая нижняя клавиатура уберётся. Webhook повторно регистрировать не нужно.
- Скорость: пакетные чтения PostgreSQL для навигации, отдельная fast очередь для изменений, PostgreSQL/HTTP pooling и typing в Telegram. Реальные этапы нажатий: `python -m tools.phone_connect telegram-speed`; скорость HTTP API: `python -m tools.phone_connect speed`. [Обновление телефона и границы замеров](docs/PERFORMANCE.md).
- WhatsApp: Cloud API, HMAC вебхуков, документы, личный чат с бизнес-номером. QR/WhatsApp Web и чтение произвольных групп отсутствуют.
- Teams: Graph-подписки разрешённых каналов с продлением; личный чат через Bot Connector с проверкой JWT, tenant и service URL.
- Groq/Gemini: JSON Schema + локальная Pydantic-валидация, timeout, суточная квота попыток. Извлечённые задачи требуют проверки пользователем.
- Расписание: IANA timezone, свободные/занятые окна, исключения дат, дедлайны, вес экзамена, дневной и недельный preview.
- Сохранённые планы: версии, optimistic concurrency, обнаружение устаревания и автоматическая перестройка worker-ом.
- Учебные занятия: ручная запись минут, остаток работы в плане, история и безопасная отмена; выполнение задачи подтверждается отдельно. Связанные устройства получают авторитетные суммы через sync protocol 5, полный журнал остаётся на основном сервере.
- Агент: контекст задач и плана, ограниченные предложения действий, отдельное подтверждение, атомарное применение.
- PDF/DOCX/PPTX/XLSX/TXT/PNG/JPEG и пользовательские VTT/SRT-субтитры: ограниченный subprocess и локальный OCR; для субтитров требуется подтверждение прав. Извлечение расписания использует confidence и подтверждение.
- Документы: private storage, семантическое JSON-превью и скачивание оригинала. Study Station: конспект, слайды, вопросы, серверная проверка ответов, экспорт DOCX/PPTX. В Telegram — учебный экран задачи, отдельное разрешение на генерацию, страницы материалов и тренировка с объяснениями. Чтение и доставка проверяют все сохранённые источники; старые наборы без происхождения заблокированы.
- RAG: локальные embeddings + cosine search, Gemini/pgvector на сервере и lexical search без модели.
- Режимы local/hybrid/cloud; внешние вызовы заблокированы в local, cloud AI требует отдельного разрешения с expiry. Автоматического cloud fallback нет.
- Desktop: Python/pywebview, локальный API + worker, OS vault, подключение отдельно собранного frontend.
- Sync: account binding, durable outbox/inbox, per-entity CAS, receipts, конфликты и tombstones; серверная миграция Supabase подготовлена.

Полная [матрица функций и границ](docs/FEATURES.md), [настройка сервисов](docs/SETUP.md), [контракт фронтенда](docs/FRONTEND.md), [архитектура и порядок дальнейшей работы](docs/PLAN.md).

## Локальный запуск

Python 3.11+. Проверен Linux; границы Windows/macOS и системные зависимости описаны в [LOCAL.md](docs/LOCAL.md). Из корня репозитория:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
mkdir -p work
python -m app.provision
uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
```

`app.provision` печатает токен для локального пользователя. Передавайте его в `Authorization: Bearer <token>`. В базе хранится хеш. Для публичного приложения используйте Supabase Auth, а не локальные токены. `.env` и каталог `work/` не коммитятся.

Во втором терминале с активной venv:

```sh
python -m dotenv run -- python -m app.worker
```

При запуске через uvicorn worker запускается отдельно; desktop launcher включает его сам. `--once` обработает одну задачу. Swagger: `http://127.0.0.1:8000/docs`; контракт: [docs/openapi.json](docs/openapi.json). `GET /api/capabilities` показывает, какие провайдеры настроены.

## Минимальный сценарий без внешних сервисов

1. `PUT /api/timetable`: `{"timezone":"Asia/Qyzylorda","available_windows":[{"weekday":0,"start":"16:00","end":"18:00"}],"blocked_windows":[{"weekday":0,"start":"16:30","end":"17:00"}]}`.
2. `POST /api/tasks`: `{"title":"Механика","subject":"Physics","duration_minutes":30,"deadline":"2030-01-08T18:00:00+05:00"}`.
3. `GET /api/plan/today?plan_date=2030-01-07` — получить preview и revision.
4. `POST /api/plan/save`: `{"plan_date":"2030-01-07","expected_version":0,"expected_revision":<revision>}`.
5. `PATCH /api/tasks/{id}/status`: `{"status":"completed"}` — watcher пометит/перестроит сохранённый план.

При подключённых AI и мессенджере добавляется цепочка webhook → jobs → task `needs_review` → подтверждение `scheduled` → план → Study Station. Личные сообщения в неразрешённых чатах не сохраняются. Автоматическое извлечение ограничено одной кандидатной задачей на сообщение.

## Проверки

```sh
pip install -r requirements-dev.txt
python -m tools.check_backend
```

Та же команда выполняется в CI при каждом push/PR: контракт OpenAPI, lint,
форматирование, тесты и desktop smoke. После изменения API обновляйте контракт
через `python -m tools.check_backend --refresh-contract`.

Опциональная проверка PostgreSQL/pgvector: отдельная **одноразовая** БД, переменные `KNOWLY_TEST_POSTGRES=<dsn>` и `KNOWLY_TEST_DISPOSABLE=1`, затем `python -m unittest discover -s tests -p test_postgres.py -v`. Тест эмулирует схемы Supabase Auth/Storage. Никогда не запускайте его на рабочем Supabase-проекте.

Для публичного запуска остаются нагрузочная проверка, наблюдение за реальным
сервером, проверка восстановления рабочих резервных копий и приёмка внешних
интеграций. Пул соединений, ingress-лимиты, квоты и удаление аккаунта уже в коде;
границы этих механизмов перечислены в матрице функций.

Развёртывание закрытого пилота на VPS $5–10/месяц: [deploy/README.md](deploy/README.md). Комплект Docker/HTTPS подготовлен; VPS и публичный домен ещё не подключены.
