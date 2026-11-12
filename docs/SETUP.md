# Настройка внешних сервисов

Все секреты — только в `.env` сервера или secret manager. В чат и frontend их передавать не нужно. Supabase проект и схема уже настроены: [состояние и подключение](../supabase/README.md). Современный publishable key помещён в локальный `.env.supabase`; серверные секреты ещё не настроены. Подключайте оставшиеся сервисы по одному.

Для тестового сервера на телефоне с уже подготовленным `.env.phone.cloud` из корня
репозитория и активной venv: `python -m tools.phone_connect storage`, затем
`python -m tools.phone_connect groq`. Ввод ключей виден только в локальном терминале;
не делитесь скриншотами. Storage проверяет приватность bucket, загружает синтетический
TXT в уникальный UUID-prefix, сравнивает скачанные байты и удаляет тестовый объект.
Groq проверяет ключ и наличие `openai/gpt-oss-20b` в списке моделей; генерацию не вызывает
и пользовательские cloud grants не создаёт. После настройки перезапустите API и worker.
`python -m tools.phone_connect chat` проверяет ответ агента через локальный API:
обновляет пользовательскую сессию либо запрашивает вход, подтверждение 18+, страну
и явное разрешение отправить Groq фразу с контекстом аккаунта. После согласия задаёт
cloud preferences и grant только для `chat` на час; existing grants сбрасываются при
изменении preferences. Предложения агента автоматически не применяются. Проверка
тратит квоту Groq; API должен работать с `.env.phone.cloud`. Worker для этого
синхронного запроса не требуется. Пароли, ключи и session-файл не отправляйте в чат.
Для Telegram после запуска Quick Tunnel: `python -m tools.phone_connect telegram`.
Введите текущий `https://….trycloudflare.com` без `/health` и токен отдельного бота
от BotFather. Команда сохраняет credentials через авторизованный Knowly API,
настраивает Telegram webhook с secret token и печатает команду `/start <code>`
на 10 минут. Отправьте её лично своему боту: worker пришлёт приветствие и меню.
API, worker и туннель должны работать постоянно,
а cloud grant для чата — оставаться активным. После смены адреса туннеля повторите
команду: существующий собственный source будет использован снова. Чужой webhook
не перезаписывается. Значение `KNOWLY_PUBLIC_BASE_URL` сохраняется для будущих
перезапусков; регистрация из CLI не требует перезапуска уже работающего API.

### Меню и кнопки Telegram

После обновления кода перезапустите API и worker, сохранив текущий туннель, затем
из активной venv запустите `python -m tools.phone_connect telegram-ui`. Команда
проверяет новую версию API локально и через сохранённый HTTPS-адрес, обновляет
webhook с `callback_query` и регистрирует команды Telegram. Повторный ввод bot token
не нужен. Отправьте боту `/menu`: доступны задачи (по пять на странице), план на
день/неделю, документы, настройки и помощь. Просмотр использует API/БД без вызова ИИ.
Предложения сопровождаются кнопками подтверждения и отмены; карточка задачи позволяет
завершить её и вернуть в работу. Даты показаны в timezone расписания (по умолчанию
Asia/Qyzylorda). После действия старые inline-кнопки по возможности удаляются.

«Настройки» → «Разрешить / продлить на час» показывает описание отправляемых Groq
данных и отдельную кнопку согласия. Только она выдаёт grants `chat` и `extraction`;
открытие настроек разрешений не меняет. Взрослый профиль и известная страна обязательны.
Разрешения можно отозвать там же. Время считается от нажатия, а повтор задания после
сбоя не продлевает разрешение и не восстанавливает его после отзыва.

Callback проверяется по webhook secret, private chat, совпадению sender/chat и
сохранённой привязке. Обработка durable, с повторной проверкой доступа перед действием
и доставкой. Идентификаторы объектов дополнительно проверяются по владельцу.
Отменённое или устаревшее предложение не применяется, повторное подтверждение не
дублирует задачи. Кнопки содержат только действия и UUID; credentials/JWT в них нет.

Проверка документов и планера на телефоне: `python -m tools.phone_verify documents`
создаёт оригинальные синтетические DOCX (с таблицей) и PPTX (два слайда), загружает
их через API, проверяет структуру preview, идентичность скачанного оригинала и HTML
viewer. Файлы остаются в аккаунте; реальное нажатие fullscreen и точность Office layout
этой командой не проверяются. `python -m tools.phone_verify planner` использует текущее
расписание либо, после ответа «да», создаёт пример с занятым интервалом. Подбирает день
без сохранённого плана, создаёт фиксированную задачу на 30 минут, проверяет размещение,
сохраняет новый план и проверяет конфликт версий. Затем завершает тестовую задачу и
до 45 секунд ожидает перестройку действующим worker. Тестовые задача и план остаются
в аккаунте. Обычная реакция worker на изменения ревизии действует и для других планов.
Извлечение задач ИИ из документов этой командой не покрывается. Для проверки в личном
Telegram-чате обновите код, перезапустите API и worker с `.env.phone.cloud`, затем
выполните `python -m tools.phone_connect document-consent` и явно разрешите Groq
обработку текстов чата и документов на час (purposes `chat` и `extraction`). Отправьте
боту небольшой TXT/DOCX/PPTX или текстовый PDF без пароля. Worker подтверждает получение,
разбирает оригинал и готовит до восьми предложений создания задач; исходное расписание
и существующие задачи документ не меняет. Недостающие даты/длительности требуют уточнения.
Каждое предложение применяется только отдельной командой `/apply`; доступ к документу
и привязке проверяется перед ИИ, после ответа и перед применением. Текст документа
передаётся отдельным недоверенным контекстом и ограничен 20 000 символами; большие
документы нужно разделить. Неподдерживаемый формат, истёкший grant и ошибки обработки
дают безопасное сообщение без provider secrets, пока API/worker и канал доставки работают.
При временном сбое есть уведомление о повторной попытке и отдельное итоговое сообщение.
Новые `SUPABASE_SECRET_KEY` передаются только через `apikey`; старые service-role JWT
остаются поддержаны. Живую проверку выполняют на телефоне: ключи в репозиторий не входят.

## 1. Supabase

1. Когда будете подключать Supabase, задайте `KNOWLY_NODE_ROLE=server`, `KNOWLY_MODE=cloud` для сервера (API и worker). Desktop остаётся `device` и получает только адрес Knowly API и пользовательскую сессию. Создайте проект, сохраните server-side PostgreSQL DSN из Connect (с `sslmode=require`), Project URL, publishable key и server-only service role key. Supabase service role key обходит RLS — разрешён только бэкенду.
2. Добавьте `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY` (legacy fallback: `SUPABASE_SERVICE_ROLE_KEY`) в окружение API и worker. Для этого проекта используется прямой PostgreSQL-драйвер; PostgREST для бизнес-мутаций не применяется.
3. На новом проекте примените все миграции: `python -m dotenv run -- python -m app.migrate`. Она создаёт таблицы, pgvector, RLS, tenant FK и закрытый bucket `knowly-private`. Альтернатива — один раз выполнить SQL из `supabase/migrations` в SQL Editor. Runner ведёт таблицу миграций; способы не следует смешивать без синхронизации журнала.
4. Выставьте `KNOWLY_AUTH_MODE=supabase`, `KNOWLY_STORAGE=supabase`. Фронтенд входит через Supabase Auth и передаёт access_token в Knowly API. API проверяет сессию через `/auth/v1/user`; refresh сессии остаётся на клиенте Supabase.
5. Сгенерируйте Fernet key для `KNOWLY_ENCRYPTION_KEY`: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Сохраните ключ отдельно от БД. При его потере коннекторы придётся переподключить. Ротация с перешифрованием пока ручная.

Таблицы с ключами, link codes, jobs и ответами тренажёра не доступны напрямую authenticated-клиенту. Остальные имеют только чтение владельцем; записи идут через API. Пользовательские UUID хранятся в текстовых столбцах для совместимости с локальной базой. Миграция `erasure_access_guard` дополнительно закрывает прямое чтение записей и оригиналов при запросе удаления, пока JWT ещё действует. Бэкенд отдельно удаляет данные Knowly, originals и Supabase Auth; резервные копии и ранее выданные внешними сервисами ссылки требуют отдельной политики хранения/отзыва. Миграция должна быть применена к целевой базе до того, как эта защита заработает.

## 2. Groq и Gemini

- `GROQ_API_KEY` + `GROQ_MODEL`: выберите доступную в вашем аккаунте модель с `json_schema` response format. Адаптер использует best-effort JSON Schema с обязательной локальной валидацией; неверный JSON не становится задачей или действием.
- `GEMINI_API_KEY` + `GEMINI_MODEL`: модель с JSON Schema/vision для расписаний и Study Station.
- `GEMINI_EMBED_MODEL`: опциональная модель embeddings. Размерность берётся из ответа, а не предполагается равной 1536. При смене модели нужны новые embedding jobs; разные модели не сравниваются.
- `KNOWLY_EXTRACT_PROVIDER=auto|ollama|llamacpp|groq|gemini`, `KNOWLY_AI_DAILY_CALLS=100`: суточный лимит попыток на пользователя в UTC. Это лимит вызовов, не точный денежный/токенный бюджет. Ошибочные попытки также расходуют квоту.

В v0.3 облачный AI требует adult/country profile и expiring purpose-specific grant через `/api/runtime/cloud-consent`; для minor/unknown он заблокирован. Gemini дополнительно выключен по умолчанию (`KNOWLY_GEMINI_ENABLED=0`), его включение требует допустимого целевого сценария по условиям провайдера. Подробности и локальные альтернативы — [LOCAL.md](LOCAL.md). Это не заменяет правовую оценку.

Модели не захардкожены: их IDs и поддержка схем меняются. Проверьте каталог и текущий доступ до выставления переменных. При отсутствующем ключе API возвращает 503. Автоматической передачи контекста другому AI-провайдеру нет.

Справка: [Groq Structured Outputs](https://console.groq.com/docs/structured-outputs), [Gemini Structured Output](https://ai.google.dev/gemini-api/docs/structured-output).

## 3. Telegram

1. Создайте бота через BotFather. Для чтения учебной группы добавьте его с необходимыми правами; видимость сообщений зависит от privacy mode и прав. Бот не получает произвольную старую историю и чужие личные чаты.
2. `POST /api/sources`: `{"platform":"telegram","allowed_channels":["-1001234567890"]}`. ID — строка; источник пока только зарегистрирован в Knowly.
3. `PUT /api/sources/{id}/credentials`: `{"bot_token":"<secret>","webhook_secret":"<random-32-or-more-chars>"}`. Credentials шифруются сервером и никогда не возвращаются.
4. Задайте `KNOWLY_PUBLIC_BASE_URL=https://your-backend.example`. Вызовите `POST /api/sources/{id}/register`. Telegram использует `/hooks/telegram/{id}`, проверяется `X-Telegram-Bot-Api-Secret-Token`.
5. Для личного агента: `POST /api/sources/{id}/link-code`, отправьте возвращённую `/start <code>` **в личном чате с ботом**. Код действует 10 минут и используется один раз; чат добавляется в allowlist и agent_channels.
6. Последующие личные сообщения идут в агент. `/apply <proposal_id>` подтверждает подготовленные им действия. Без подтверждения план не меняется.

Один bot token используйте для одного source: Telegram хранит один webhook на бота. Для многих пользователей нужен отдельный shared-bot router; текущий контракт предназначен для индивидуального подключения. Поддерживаются текст/правки/document; фото и voice attachments вне этого адаптера.

Справка: [Telegram Bot API](https://core.telegram.org/bots/api#setwebhook).

## 4. WhatsApp

1. Настройте Meta app с WhatsApp Business Cloud API и бизнес-номером; сначала можно использовать тестовый номер.
2. Создайте source `platform=whatsapp`, `allowed_channels` — разрешённые номера отправителей. Для личного агента список можно оставить пустым, затем привязать чат кодом.
3. Credentials: `access_token`, `phone_number_id`, `app_secret`, `verify_token` (32+ символа). Установите текущую поддерживаемую версию `META_GRAPH_VERSION` (например, точное значение из вашего Meta dashboard).
4. Callback `/hooks/whatsapp/{id}`: GET challenge с verify token, POST с проверкой `X-Hub-Signature-256`. Подпишитесь в Meta на `messages`; `/register` вернёт URL и напомнит о ручной настройке, но не притворяется, что подписка уже включена.
5. Получите link-code и отправьте `/link <code>` бизнес-номеру. Личные ответы отправляются в ответ на входящее сообщение. Вне разрешённого окна сервиса Meta может требовать approved template; шаблоны и проактивные рассылки здесь не реализованы.

Не используется Baileys, QR login и доступ к личной WhatsApp-сессии. Чтение произвольных школьных групп не обещается; доступность групповых функций проверяется отдельно для конкретного аккаунта и актуального API.

Справка: [WhatsApp Cloud API](https://developers.facebook.com/docs/whatsapp/cloud-api/).

## 5. Microsoft Teams

### Учебные каналы через Graph

1. Создайте Entra application в учебном tenant. Нужны согласованные администратором права чтения нужных каналов (например, `ChannelMessage.Read.All` либо подходящий RSC-сценарий). Личные Microsoft-аккаунты не эквивалентны школьному tenant.
2. Source `platform=ms_teams`; channel ID в allowlist имеет вид `team_id/channel_id`.
3. Credentials: `tenant_id`, `client_id`, `client_secret`, `client_state` (32+ символа).
4. `/register` создаст отдельную subscription для каждого разрешённого канала на 45 минут. Worker каждые 30 секунд проверяет приближение срока и продлевает подписки. Вебхук сначала проверяет `clientState` и канал, затем ставит Graph fetch в очередь.
5. Это app-only client credentials, не полноценный пользовательский OAuth onboarding. При недоступных правах API вернёт ошибку. История, удалённые сообщения, replies и пропущенные уведомления пока не сверяются отдельным reconciliation-проходом.

Справка: [Graph change notifications для Teams](https://learn.microsoft.com/en-us/graph/teams-changenotifications-chatmessage).

### Личный агент через Bot Connector

Настройте Azure Bot с тем же App ID и разрешите Teams channel. Messaging endpoint: `https://your-backend.example/hooks/teams-bot/{source_id}`. Установите bot Teams app в personal scope. Получите link-code Knowly и отправьте `/link <code>` боту. Поддерживается single-tenant personal conversation.

Подпись сообщений проверяется по ключам Microsoft. Неизвестные идентификаторы
не вызывают отдельную загрузку ключей для каждого запроса: одновременные проверки
используют одну загрузку, повторная попытка ограничена минутой. При настоящей
смене ключа сообщение с новым идентификатором может временно отклоняться до
следующей проверки. Просроченный ключ не используется при недоступности Microsoft.

Проверяются подпись RS256, issuer, audience, exp/nbf, endorsement msteams, tenant и совпадение service URL с подписанным claim. Только после привязки сохраняется маршрут ответа. Эмулятор без авторизации не поддерживается. Microsoft sovereign clouds требуют других endpoints и пока не поддерживаются.

Справка: [Bot Connector authentication](https://learn.microsoft.com/en-us/azure/bot-service/rest-api/bot-framework-rest-connector-authentication?view=azure-bot-service-4.0).

## Эксплуатация

API и worker должны иметь одинаковые env, доступ к БД/Storage и ключу шифрования. Для локального хранилища нужен общий постоянный диск; для отдельных контейнеров используйте Supabase Storage. При недоступной сети worker делает до пяти попыток с backoff. Ошибки jobs хранят только тип исключения, без токенов и полного provider response. `delivery_unknown` требует проверки доставки перед ручным повтором.

Разрешите egress к Supabase-проекту, `api.groq.com`, `generativelanguage.googleapis.com`, `api.telegram.org`, `graph.facebook.com`, media hosts Meta, `graph.microsoft.com`, `login.microsoftonline.com`, `login.botframework.com` и используемому региональному Bot Connector host. Не отключайте TLS. Используйте ограничение входящих запросов и таймауты на reverse proxy.
