# Knowly Backend

Knowly превращает разрешённые учебные сообщения и документы в задачи, расписание и учебные материалы. Этот репозиторий содержит API и отдельный worker. Фронтенд разрабатывается отдельно.

**Состояние: v0.3, локальный и гибридный backend.** Supabase — основная серверная БД: проект и схема уже [настроены через MCP](supabase/README.md), подключение запущенного API требует серверных секретов. Устройство работает на SQLite или опциональном SQLCipher. Есть локальные Ollama/llama.cpp, OCR, адаптер whisper.cpp, нативный launcher, автономный viewer и явная синхронизация с конфликтами. Аккаунты внешних сервисов, реальные модели и GPU не настроены: их живая работа ещё требует проверки. Основной frontend разрабатывается отдельно. [Локальный запуск, CPU/GPU, desktop и sync](docs/LOCAL.md).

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
- Агент: контекст задач и плана, ограниченные предложения действий, отдельное подтверждение, атомарное применение.
- PDF/DOCX/PPTX/XLSX/TXT/PNG/JPEG: ограниченный subprocess и локальный OCR; извлечение расписания с confidence и подтверждением.
- Документы: private storage, семантическое JSON-превью и скачивание оригинала. Study Station: конспект, слайды, вопросы, серверная проверка ответов, экспорт DOCX/PPTX.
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
python -m unittest discover -s tests -v
pip install -r requirements-dev.txt
ruff check app tests
ruff format --check app tests
```

Опциональная проверка PostgreSQL/pgvector: отдельная **одноразовая** БД, переменные `KNOWLY_TEST_POSTGRES=<dsn>` и `KNOWLY_TEST_DISPOSABLE=1`, затем `python -m unittest discover -s tests -p test_postgres.py -v`. Тест эмулирует схемы Supabase Auth/Storage. Никогда не запускайте его на рабочем Supabase-проекте.

Перед публичным запуском нужны нагрузочная проверка, пул соединений/async DB, ingress rate limiting, мониторинг, политика удаления/retention, резервное копирование и живые тесты всех внешних интеграций. См. конкретные ограничения в матрице функций.

Развёртывание закрытого пилота на VPS $5–10/месяц: [deploy/README.md](deploy/README.md). Комплект Docker/HTTPS подготовлен; VPS и публичный домен ещё не подключены.
