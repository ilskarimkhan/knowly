# Закрытый пилот Knowly на недорогом VPS

Выбор пользователя: каждый подключает своего бота; первый тестовый аккаунт — взрослый (18+); бюджет сервера $5–10/месяц. Этот комплект готовит развёртывание, но VPS ещё не арендован, DNS и внешние аккаунты не подключены.

## Рекомендуемая конфигурация

Для первого небольшого теста: **Hoster.kz Cloud 1-2-25**, Казахстан, 1 vCPU, 2 GB RAM, 25 GB NVMe, Ubuntu 24.04 LTS без платной панели управления. На [официальной странице](https://hoster.kz/cloud/vps/) указан тариф **3 800 ₸/месяц**. По [курсу НБК 24.10.2026](https://nationalbank.kz/ru/exchangerates/ezhednevnye-oficialnye-rynochnye-kursy-valyut/) 451,05 ₸ за USD это примерно **$8,43**. Конечную цену, наличие и публичный IPv4 проверить в заказе до оплаты.

Это оценка для малой нагрузки: API, один worker и HTTPS proxy. Потребление и задержки на самом VPS ещё не измерялись; массовый OCR и большие файлы могут потребовать больше RAM. Контейнеры ограничены по памяти/процессам, но это не полноценная защита от публичной нагрузки. GPU и серверная LLM в этот бюджет не входят; AI первого теста — Groq API. Локальный режим на компьютере пользователя остаётся отдельным вариантом.

Страна VPS — физическое место сервера, а не список стран пользователей. Для первого теста достаточно одного VPS. Supabase сейчас размещён в Сеуле и использует Free plan; казахстанский VPS сам по себе не переносит туда БД/Auth/Storage/backup и не решает требования локализации школьных данных.

Цена VPS не включает платные вызовы AI, WhatsApp и другие будущие услуги. Ограничение KNOWLY_AI_DAILY_CALLS=20 — число попыток на пользователя, не денежный лимит и не общий бюджет организации. Для теста держать доступ закрытым и контролировать usage провайдеров; платные тарифы не активировать без отдельного решения владельца.

## Домен покупать пока не обязательно

Для первого теста подходит бесплатный поддомен [DuckDNS](https://www.duckdns.org/), например `<свободное-имя>.duckdns.org`. Имя выбирает владелец аккаунта, его доступность не проверялась. После получения VPS укажите его публичный IPv4 в DuckDNS. Токен DuckDNS не нужно отправлять в чат; для статичного IP достаточно настройки записи в панели, без фонового DNS updater.

Caddy получит HTTPS certificate после корректного DNS и доступности 80/443. Получение/продление сертификата ещё не проверено на вашем домене: поддомен и VPS пока не созданы. Для собственного домена впоследствии достаточно направить API hostname на VPS и сменить KNOWLY_DOMAIN.

## Состав

- `Dockerfile`: Python 3.12, API/worker, Poppler, Tesseract eng/rus/kaz, eSpeak NG и FFmpeg для локальных голосовых ответов, непривилегированный UID 10001. Desktop/GPU binaries и модели не устанавливаются.
- `compose.yaml`: API + worker + отдельный parser без application credentials + Caddy. Parser подключён только к internal network без интернет-маршрута. Наружу только 80/443, read-only rootfs, tmpfs, process/memory limits, ограниченные Docker logs. Для deploy/.env требуется отдельный случайный KNOWLY_PARSER_TOKEN; в parser не передаётся общий env_file.
- `Caddyfile`: автоматический HTTPS; docs/openapi endpoints не публикуются; webhook routes идут в API и проверяются адаптерами.
- `preflight.py`: проверка конфигурации без вывода credential values; `--database` добавляет read-only readiness check миграций/RLS/bucket.
- `constraints.txt`: pins из проверенной 0.3 inventory; optional desktop dependencies от этого не устанавливаются. Образы Python/Caddy также закреплены digest. Это не заменяет регулярное обновление ОС и security scan.
- `../.dockerignore`: allowlist не пускает .env, work/, .git и локальные credentials в build context.

`KNOWLY_PARSER_SANDBOX=limits` здесь означает только resource limits и очищенный env. Настоящая изоляция парсера без доступа к app secrets/egress из review ещё не завершена. Не включайте privileged Docker ради bubblewrap. Этот комплект предназначен для ограниченного теста на синтетических материалах; public rollout требует закрыть оставшиеся [риски](../docs/reviews/FOLLOWUP-0.3.md).

## Порядок развёртывания после получения VPS

Docker Engine + Compose plugin устанавливаются по [официальной инструкции Ubuntu](https://docs.docker.com/engine/install/ubuntu/). В firewall разрешить входящий SSH для администратора и 80/443; не открывать 8000 и PostgreSQL. Установить security updates. Доступ к серверу — SSH keys/защищённые настройки окружения, не пароль в чате.

Из корня clone репозитория:

```sh
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
# Заполнить deploy/.env в защищённой сессии на сервере.
docker compose --env-file deploy/.env -f deploy/compose.yaml build api
docker compose --env-file deploy/.env -f deploy/compose.yaml run --rm --no-deps api python deploy/preflight.py --database
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d
```

Нужны реальный KNOWLY_DOMAIN, server-only DATABASE_URL с TLS, Supabase publishable key, Storage service key, постоянный Fernet key, GROQ_API_KEY и совместимая модель. URL Supabase и схема уже подготовлены; MCP не настроил рабочий DSN/секреты API. API и worker получают одинаковый профиль. Ключ шифрования создаётся один раз и сохраняется отдельно: не менять его при каждом restart, иначе source credentials станут недоступны.

Не используйте `docker compose config` без `--quiet` в публичных логах: resolved config может содержать секреты. `/health` — только liveness, он не доказывает готовность БД/AI. Preflight не проверяет платежи, права провайдеров и сценарий целиком. При Supabase Auth backend отказывается от SQLite fallback.

Caddy ограничивает время чтения заголовков и тела; приложение дополнительно
ограничивает число одновременных загрузок, их время и общую память. По умолчанию
тело обычного запроса должно поступить за 30 секунд, multipart-загрузка и sync —
за 90 секунд. Для очень медленной сети можно настроить
`KNOWLY_HTTP_BODY_TIMEOUT_SECONDS` и `KNOWLY_HTTP_UPLOAD_TIMEOUT_SECONDS` в
диапазоне 0,05–300 секунд; внешний Caddy также ограничивает чтение тела двумя минутами.
`KNOWLY_MAX_BODY_INFLIGHT`, `KNOWLY_MAX_BODY_PER_PEER` и
`KNOWLY_HTTP_BODY_BUDGET_BYTES` задают лимиты на процесс. Caddy соединяется с API
через отдельную сеть; Uvicorn доверяет forwarded-заголовкам только с его IP. Если
подсеть Docker пересекается с существующей, вместе измените `KNOWLY_EDGE_SUBNET`
и `KNOWLY_EDGE_IP` в настройках Compose. Доверие произвольным прокси через `*`
позволит подменять адрес клиента и ослабит лимиты.

API и worker на сервере откажутся запускаться, если в `public.knowly_migrations`
не отмечены все миграции сборки или отсутствуют таблицы удаления аккаунта.
Docker healthcheck использует `/ready` и ожидает работающий worker. Это не запуск
миграций: сначала проверьте backup и выполните их на отдельной тестовой БД,
затем примените согласованным способом к целевой БД. Supabase MCP и Knowly
ведут разные журналы миграций: нельзя вручную отмечать миграцию выполненной,
пока её содержимое и соответствие схемы не проверены. Встроенный `python -m
app.migrate` ведёт журнал Knowly и исполняет отсутствующие файлы в транзакции.
Его нельзя запускать на рабочей БД, не проверив историю и совместимость.

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml ps
# После изменения кода:
docker compose --env-file deploy/.env -f deploy/compose.yaml build api
docker compose --env-file deploy/.env -f deploy/compose.yaml up -d
```

Рабочие таблицы и originals — в Supabase, TLS certificates — в caddy volumes. Миграции контейнерами автоматически не применяются; перед каждым обновлением проверяйте состояние текущей БД и выполняйте preflight. На 4 ноября 2026 года в подключённой Supabase отсутствуют миграции study pack versions, calendar change outbox и Microsoft OAuth. Пароли и ключи отсутствуют в Git/Docker image. Это не отменяет необходимости защитить сам Docker host и процесс, которому выданы серверные credentials.

## Первое подключение ботов

После review добавлены общие квоты, учёт токенов и опциональные консервативные
денежные резервы по явно заданным ценам модели. Настройки, обновление и границы
стирания/резервных копий: [RELIABILITY.md](../docs/RELIABILITY.md). Для проверки
границы parser: `python tools/parser_container_probe.py --image knowly-backend:pilot`.

1. Войти тестовым 18+ аккаунтом через Supabase Auth. Указать фактическую страну/adult profile и дать expiring permission для нужных AI purposes. Gemini остаётся выключенным. Adult self-declaration не является проверкой возраста или разрешением на обработку данных детей.
2. Настроить source, зашифрованные credentials и webhook по [SETUP.md](../docs/SETUP.md). Взять link code и привязать личный чат. У одного Telegram token один source/webhook.
3. Проверить сообщение → job → AI reply, подтверждение изменения плана, retries и отключение источника. Только после этой проверки расширять тестирование.

Для Telegram собственный бот создаётся через BotFather. Для WhatsApp индивидуальное подключение означает собственный WhatsApp Business Platform account/номер и разрешённый Meta сценарий, а не QR-вход в обычный личный аккаунт. Сначала можно использовать тестовый номер Meta. Teams требует своего tenant/app registration и администраторских разрешений. Регистрация аккаунтов, ключи и Meta eligibility ещё не выполнены этим комплектом.

## Что проверено здесь

- Docker image реально собран; Compose и Caddy configuration валидны.
- `tools/pilot_container_probe.py` проверяет непривилегированный read-only container: HTTP API → task/plan → upload → parser subprocess → viewer/download → реальный worker rebuild. Используются отдельная SQLite в tmpfs и синтетические данные; managed Supabase/реальные provider API этот probe не вызывает.
- Preflight обрабатывает незаполненную конфигурацию без раскрытия значений. Live DSN readiness, публичный HTTPS certificate и реальный хостинг ещё требуют проверки после предоставления доступа.

```sh
python tools/pilot_container_probe.py --image knowly-backend:pilot
```


Проверки эксплуатации: `/health` остаётся liveness; `/ready` отдельно проверяет
основную схему БД и свежие сигналы обработчиков worker (server по умолчанию требует
worker). Миграции применяются перед запуском новой сборки. Для нескольких установок
с одной БД задавайте одинаковый `KNOWLY_DEPLOYMENT_ID` у API/worker каждой установки
и разные значения между установками. Подробности, TTL и границы:
[WORKER-HEALTH-2026-10-27](../docs/reviews/WORKER-HEALTH-2026-10-27.md).

