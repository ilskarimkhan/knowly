# Knowly: локальная работа и CPU/GPU

Версия 0.3. Supabase — основная **серверная** БД после подключения. SQLite/SQLCipher — рабочая база устройства и офлайн-кэш. Она не заменяет Supabase на сервере. Hosted проект и схема уже [настроены через MCP](../supabase/README.md); для запуска API нужны серверные секреты. Локальный режим их не требует.

Вычисления выполняются на машине, где запущен Knowly runtime. Чтобы использовать CPU/GPU компьютера ученика, нужен локальный launcher/companion. Веб-страница, обращающаяся только к облачному API, не получает доступ к видеокарте пользователя через эту настройку. WebGPU в браузере в эту версию не входит.

## Режимы и границы

| Режим | Обработка | Сеть |
|---|---|---|
| `local` | Документы, OCR, планер, viewer, поиск, локальные модели | Внешние адаптеры Knowly, Supabase Auth/Storage и sync заблокированы; loopback inference разрешён |
| `hybrid` | `auto` выбирает локальный AI | Cloud AI только при явном выборе провайдера и действующем разрешении; sync отдельно включается пользователем |
| `cloud` | `auto` выбирает `KNOWLY_CLOUD_PROVIDER` | Те же проверки разрешений; локальная модель остаётся доступна по явному выбору |

`KNOWLY_MODE` задаёт границу процесса; пользователь может сузить её в `/api/runtime/preferences`. В процессе `local` нельзя включить облако через API. `KNOWLY_OFFLINE=1` также блокирует внешние адаптеры. Автоматического перехода с неисправной локальной модели на облачную нет. Граница относится к коду Knowly, не является системным firewall: отдельно установленный Ollama и другие процессы должны иметь свою офлайн-конфигурацию.

`KNOWLY_NODE_ROLE=device` всегда использует локальную БД и local storage, даже если в окружении случайно присутствуют серверные переменные. Настольный launcher также удаляет `DATABASE_URL` из своего окружения. `server` использует `DATABASE_URL`, когда он настроен, а SQLite допускается для разработки/тестов сервера. Не раздавайте desktop-приложению DSN или service role key.

## Настольный запуск

Используется Python + pywebview: одна кодовая база backend, нативное окно ОС и локальный HTTP API. Это рабочая оболочка для отдельно разрабатываемого фронтенда. Она не содержит нового дизайна основного интерфейса. Tauri/Rust не добавляются как обязательный второй runtime.

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt -r requirements-desktop.txt
python -m app.desktop --mode local
# Подключить готовый frontend:
python -m app.desktop --mode local --frontend /absolute/path/to/frontend/dist
```

На Linux для окна нужен системный GTK/WebKit backend pywebview (пакеты зависят от дистрибутива). На Windows требуется WebView2, на macOS используется системный WebKit. `--headless` запускает тот же API/worker без окна; `--ephemeral` создаёт полностью одноразовый профиль для проверок. Для постоянного профиля требуется работающее OS-хранилище `keyring`: Windows Credential Manager, macOS Keychain или Linux Secret Service. При его недоступности launcher не сохраняет ключ в открытый конфигурационный файл.

API слушает **127.0.0.1**, порт по умолчанию выбирается ОС. API и worker работают вместе; при закрытии приложения worker останавливается. Все данные профиля сохраняются между запусками, кроме режима `--ephemeral`. Серверные API/worker по-прежнему можно запускать отдельно через uvicorn и `app.worker`.

Frontend получает `{api_url, user_id, access_token}` через `window.pywebview.api.bootstrap()` только на локальной странице `/desktop/`. Пример адаптера — `app/desktop_assets/bridge.js`: событие `knowlyready`, затем `window.knowly.request('/api/...')`. Bearer остаётся в памяти frontend; не помещайте его в URL или localStorage. `window.knowly.fullscreen()` переключает нативное окно. Для headless-разработки есть `session.json` с правами 0600 в каталоге профиля; это временный дескриптор активной сессии, удаляемый при штатном завершении. Не коммитьте и не логируйте его.

## Локальный AI и ускорение

| Процесс | CPU | GPU |
|---|---|---|
| PDF/DOCX/PPTX/XLSX/TXT, планер, viewer | Да | Не требуется |
| Tesseract OCR / eSpeak NG | Да | Эти адаптеры GPU не используют |
| Генерация и embeddings | Ollama или llama.cpp CPU runtime | CUDA/Metal/ROCm/Vulkan — в зависимости от сборки runtime, драйвера и модели |
| Распознавание речи | whisper.cpp | Поддерживаемая ускоренная сборка whisper.cpp |

Knowly не устанавливает драйверы, модели или исполняемые файлы автоматически. Оператор выбирает лицензию и загружает модель заранее. Наличие видеокарты не гарантирует, что она используется; смотрите логи runtime и `/api/runtime`. Эндпоинт сообщает CPU/RAM, диагностические признаки ускорителей и загруженные Ollama models/`size_vram`, но `acceleration_verified` остаётся false: автоматического benchmark нет.

### Ollama

Установите Ollama, выберите локальную multilingual instruct-модель с поддержкой structured output и отдельно embedding-модель. `ollama pull <chosen-model>` — явная подготовка с интернетом, не действие Knowly. До офлайн-запуска включите `OLLAMA_NO_CLOUD=1` в окружении **Ollama**, используйте локальные модели и при необходимости запретите egress процессу на уровне ОС. Известные имена с `cloud` Knowly отвергает; alias или сторонний runtime всё равно остаётся доверенной локальной службой.

```sh
export OLLAMA_URL=http://127.0.0.1:11434
export OLLAMA_MODEL="chosen-installed-instruct-model"
export OLLAMA_EMBED_MODEL="chosen-installed-embedding-model"
export KNOWLY_LOCAL_PROVIDER=ollama
export KNOWLY_CPU_THREADS=4
# Не задавайте GPU_LAYERS для выбора runtime по умолчанию.
# 0 — CPU; положительное число — запрос количества GPU layers, поддержка зависит от runtime.
export KNOWLY_GPU_LAYERS=0
python -m app.desktop --mode local
```

Имена chosen-installed-* — placeholders: подставьте IDs действительно установленных моделей. Ollama endpoint ограничен буквальным loopback origin; redirects и использование системного HTTP proxy для loopback отключены. При отсутствующей модели возвращается 503, вызов `/api/pull` отсутствует.

### llama.cpp

Запустите проверенную сборку `llama-server` с локальным GGUF:

```sh
llama-server --model /models/chosen-model.gguf --host 127.0.0.1 --port 8080 --threads 4 --n-gpu-layers 0
export KNOWLY_LOCAL_PROVIDER=llamacpp
export LLAMACPP_URL=http://127.0.0.1:8080
export LLAMACPP_MODEL=local
python -m app.desktop --mode local
```

Для локальной embedding-модели семейства E5 можно задать `KNOWLY_EMBED_FORMAT=e5` при условии, что embedding-сервер сам не добавляет префиксы. Переключение формата создаёт отдельный индекс и требует повторной индексации документов. Подробнее: [оценка поиска](RETRIEVAL_EVAL.md).

Для GPU измените flags самого llama-server в соответствии со сборкой и объёмом VRAM. Для embeddings запустите отдельный compatible model/server с включённым `/v1/embeddings`, задайте `LLAMACPP_EMBED_URL=http://127.0.0.1:8081` и `LLAMACPP_EMBED_MODEL` (по умолчанию URL совпадает с chat server, если отдельный не задан). Не используйте одну несовместимую модель одновременно для chat и embeddings. Все ответы AI проверяются Pydantic; неверное предложение не становится действием агента. Действия требуют подтверждения пользователя.

## OCR, речь, документы

- Установите Tesseract и нужные language packs; `KNOWLY_OCR_LANGUAGES=rus+eng` только после установки этих языков. Для `kaz` сначала проверьте наличие и качество пакета. По умолчанию используется `eng`.
- Для сканированных PDF нужен Poppler (`pdftoppm`). OCR ограничен 30 страницами, входом 10 MiB, таймаутом и ресурсами. Изображения и пустые PDF проходят локальный OCR в upload/timetable pipeline. Если инструмента нет, возвращается состояние OCR_REQUIRED/503 — изображение не передаётся облаку автоматически.
- `POST /api/runtime/ocr`: multipart `file`, PNG/JPEG/PDF → semantic pages + text.
- Для STT установите whisper.cpp и локальную мультиязычную модель: `WHISPER_CPP_BIN=/path/to/whisper-cli`, `WHISPER_MODEL_PATH=/models/ggml-base.bin`; также нужен ffmpeg. `POST /api/runtime/transcribe` принимает аудио до 10 MiB/180 секунд. Декодирование ограничено file/pipe protocols. Аудио удаляется вместе с временным каталогом, транскрипт возвращается вызывающему клиенту. Для CPU установите GPU_LAYERS=0; для GPU нужна подходящая сборка. Ограничение subprocess RAM — 1 GiB, поэтому крупные модели могут не поместиться.
- Для локального TTS установите eSpeak NG; `POST /api/runtime/speak` с `{text}` возвращает WAV. Голос задаётся `KNOWLY_TTS_VOICE`. Это отдельные STT → agent → TTS вызовы, не realtime voice tutor.
- `GET /api/documents/{id}/viewer` возвращает автономный HTML с клавишами ←/→, таблицами и Fullscreen API. Получайте его с Bearer через fetch, затем открывайте Blob URL/iframe. Для нативного окна есть bridge fullscreen. Ни внешних Office viewers, ни CDN не требуется.
- `POST /api/documents/{id}/index` ставит построение embeddings существующего документа в очередь. После установки/смены embedding-модели и после sync библиотеку можно переиндексировать. При недоступности embeddings поиск использует локальные слова и сообщает `semantic_unavailable`, без отправки запроса другому AI.
- Viewer семантический: точные шрифты, картинки, анимация, сложная вёрстка и исходная пагинация Office не воспроизводятся. DOCX/PPTX экспорт Study Station доступен локально.

Парсеры получают очищенное окружение, ограниченную конкуренцию, CPU/RAM/time/output bounds и отдельный временный каталог. `KNOWLY_PARSER_SANDBOX=required` требует Linux bubblewrap с запретом сети и файловыми mounts; при невозможности запуска обработка прекращается. `limits` — стандартный переносимый режим, **не полноценная песочница**. Windows поддерживает родительские timeout/output bounds, POSIX resource limits там отсутствуют; перед native Windows-релизом нужны Job Objects/изоляция и отдельная проверка. STT в `required` пока требует выделенного worker с явно разрешёнными model/GPU mounts и возвращает 503 в общем parser worker.

При загрузке оригинала, файлов мессенджеров и результата отдельного парсера
размер проверяется по мере чтения, даже если сервер не прислал `Content-Length`
или указал неверный размер. Оригинал ограничен 10 MiB, результат парсера — 4 MiB.
Эти запросы требуют ответа без HTTP-сжатия (`Accept-Encoding: identity`):
прокси или поставщик, который принудительно сжимает ответ, вызовет ошибку вместо
неограниченной распаковки. Для локальных зашифрованных файлов лимит учитывает
служебную оболочку шифрования. Эта защита не заменяет изоляцию парсера.

## Защита локального хранения

Оригиналы шифруются Fernet, когда задан ключ профиля; desktop создаёт его в OS vault. SQLite по умолчанию защищён правами файла 0600, но **не шифруется**. Для полной локальной БД есть опциональный SQLCipher:

```sh
# Готовый wheel проверен на Linux x86_64:
pip install -r requirements-local-encryption.txt
python -m app.desktop --mode local --database-cipher sqlcipher --data-dir /path/to/new/encrypted-profile
```

На macOS/Windows нужен отдельно проверенный SQLCipher driver; тихого отката к plaintext нет. Для смены cipher используйте новый профиль: автоматическое преобразование существующей БД не выполняется. В encrypted mode шифруется также содержимое outbox/conflicts. Потеря ключа означает потерю доступа; предусмотрите безопасное восстановление OS vault. Полное шифрование диска ОС рекомендуется независимо от выбранного режима. Это не защита от процесса, уже работающего с правами вошедшего пользователя, и не zero-knowledge система.

## Явное подключение облачного AI

Сначала запустите процесс в hybrid/cloud и задайте конфигурацию провайдера. Затем:

1. `PUT /api/runtime/preferences`: `{mode:"hybrid",age_group:"adult",country:"KZ"}` для допустимого взрослого сценария. Изменение настроек удаляет старые cloud grants.
2. `POST /api/runtime/cloud-consent`: `{provider:"groq",purposes:["chat","study"],expires_in_seconds:3600,acknowledged_external_processing:true}`. Срок максимум 24 часа; embeddings/timetable/extraction требуют своих purposes.
3. В запросе явно выберите `provider:"groq"`. В cloud режиме auto выбирает облачного провайдера, но grant всё равно проверяется перед отправкой.
4. `DELETE /api/runtime/cloud-consent` отзывает все такие разрешения. Уже отправленный запрос нельзя отозвать у провайдера; последующие обращения блокируются.

Для несовершеннолетнего или неизвестного возраста cloud AI сейчас блокируется: guardian/school authorization ещё не реализованы. Самостоятельно заданный `adult` не является юридической проверкой возраста. Gemini дополнительно выключен по умолчанию; `KNOWLY_GEMINI_ENABLED=1` допустим только после проверки применимости условий ко **всему** сценарию приложения, а не как обход ограничения для школьного продукта. РФ для Gemini блокируется. Эти guards не являются универсальным подтверждением законности передачи данных. См. правовой review.

## Синхронизация с Supabase позже

```mermaid
flowchart LR
  F[Отдельный frontend] --> D[Локальный Knowly API]
  D --> L[SQLite / SQLCipher + private originals]
  D --> M[Loopback model runtime CPU/GPU]
  D -->|явное включение + access token| A[Knowly server API]
  A --> S[Supabase Auth / PostgreSQL / private Storage]
```

На сервере: `KNOWLY_NODE_ROLE=server`, `KNOWLY_MODE=cloud`, PostgreSQL DSN и обе миграции, Supabase Auth/Storage. Вход frontend через Supabase Auth остаётся задачей отдельного frontend. В desktop: `KNOWLY_SYNC_URL=https://your-knowly-api.example`, **без** DSN/service role key.

1. Войти в нужный Supabase-аккаунт и явно подтвердить его UUID.
2. `PUT /api/sync/settings`: `{enabled:true,remote_user_id:"<supabase-user-uuid>"}`.
3. `POST /api/sync/run`: `{access_token:"<short-lived-user-access-token>"}`. Токен используется в памяти одного прохода и не сохраняется в jobs/outbox. Перед передачей данных проверяется `/api/sync/identity`. Другой аккаунт требует отдельного локального профиля.
4. Смотреть `/api/sync/status`. При conflict пользователь выбирает версию через `/api/sync/resolve`: `{entity_type,entity_id,keep:"local"|"remote"}`. До выбора обе версии сохраняются.
5. Повторять run по явному действию/согласованному циклу frontend, пока закончится pending/has_more. Один проход ограничен 50 исходящими операциями и 100 входящими состояниями; задания остаются на диске при отсутствии сети. Приложение само не обновляет Supabase-сессию и не начинает sync по таймеру без клиента.

Проверки состояния и транзакции синхронизации выполняются вне основного цикла
обработки запросов. Разрешение синхронизации проверяется снова после ответа сети;
при отмене операции сохранение файла не прерывается посреди транзакции. Начальная
сверка загружает имеющиеся состояния пакетами, но по-прежнему проверяет происхождение
каждой сущности, чтобы не пропустить отзыв доступа. Скорость на больших реальных
аккаунтах ещё необходимо измерить.

Синхронизируются задачи, расписание и документы с оригиналами/preview/AI-permission. Передача готовых учебных наборов временно отключена: прежний протокол мог передать их текст после отзыва доступа и раскрывал ключи тестов. `/api/sync/status` показывает `study_material_sync: "disabled"`, `learning_data_sync: "not_supported"`, `blocked_resource_pending` и `blocked_resource_deferred`; отложенные локальные данные сохраняются. `pending` считает доступные к отправке операции, а `pending_total` включает и временно заблокированные. Отдельные локально созданные материалы продолжают работать на исходном узле. Карточки и история повторения автоматически также не синхронизируются; доступен отдельный подтверждаемый ручной перенос. Plans пересчитываются из задач/расписания; локальные попытки drills, история чата, source credentials, webhooks, сообщения источников, AI grants, jobs и vectors между устройствами не копируются. Embeddings можно построить заново локально. Пользователь должен видеть этот состав при включении sync.

Требуется sync protocol 4 на обоих узлах: старый протокол 3 отклоняется до передачи данных. Версии принадлежат каноническому серверу. Запись содержит base_version; устаревшая правка не перезаписывает данные. UUID операций и receipts дают повторяемую доставку; удаление передаётся tombstone. Изменение во время upload остаётся в outbox. Конфликты учебных наборов временно нельзя применять; их содержимое скрыто в статусе. Эта защита действует после обновления всех API и не удаляет уже скачанные файлы или ранее полученные ответы с устройств. Офлайн-проверка на устройстве под контролем пользователя не может надёжно скрыть от его владельца уже переданный ключ ответа. Sync по документам не равен полной регуляторной процедуре стирания аккаунта/backup/history; отдельный lifecycle из review ещё требуется.

Мессенджеры всегда требуют интернета. Для наблюдения при выключенном компьютере нужны сервер и worker; desktop не может работать после выключения устройства. Сетевые адаптеры отключены в local mode.

## Сборка и проверки

```sh
pyinstaller --clean desktop/knowly.spec
python -m unittest discover -s tests -v
python tools/desktop_smoke.py
python tools/desktop_smoke.py --binary dist/knowly/knowly
```

Сборка создаётся отдельно на каждой ОС; cross-compilation не обещается. Для публичного дистрибутива нужны подпись Windows/macOS, проверка лицензий bundled libraries и подписанный канал обновлений. Автоматический updater не включён. Linux headless package проверен; нативное окно, Windows/macOS, реальные модели и GPU требуют проверки на соответствующих машинах.
