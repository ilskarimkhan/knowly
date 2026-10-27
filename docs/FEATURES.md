# Матрица функций Knowly v0.3

Telegram: [настройка учебных окон, пояса и пресеты черновиков](reviews/TELEGRAM-SETUP-2026-10-27.md)
добавлены после исходного обзора; клиентская проверка на телефоне ещё требуется.

**Обновление 27.10:** после обзора реализованы этап приватности и часть этапа
качества извлечения. Текущие возможности и незакрытые критерии:
[отчёт этапа 2](reviews/STAGE2-2026-10-27.md).
Исходные находки и порядок исправлений:
[critical review](reviews/CRITICAL-2026-10-26.md),
[план разработки](reviews/DEVELOPMENT-PLAN-2026-10-26.md).
Исходный review описывает состояние до исправлений.

Исправления review от 25.10: сессии и учёт сохранённых дней, история по времени,
цитаты/исправления предложений, SQL-квоты, учёт расходов, удаление данных и
отдельный hosted parser — [RELIABILITY.md](RELIABILITY.md). Набор оценки и план
закрытого пилота — [PILOT.md](PILOT.md).

«Реализовано» означает наличие кода и локальной/контрактной проверки. В закрытом тесте на телефоне отдельно проверены Supabase, Groq, Telegram, документы и планер; это не означает подключения всех остальных внешних сервисов или готовности к production. Ключи не входят в репозиторий.

| Область | Реализовано | Граница / следующий шаг |
|---|---|---|
| БД | SQLite/SQLCipher на устройстве, PostgreSQL/Supabase на сервере, tenant FK, RLS, pgvector | Managed Supabase schema применена через MCP и подключена в телефонном пилоте; далее pool/load/backup проверки |
| Auth | Provisioned local tokens; проверка Supabase access token через Auth API; desktop OS vault | Frontend login/refresh отдельно; local token revoke/rotation не автоматизированы |
| Приватность | Allowlist до записи/AI, отзыв доступа к истории/предложениям, шифрование credentials, private storage, отзыв с очередью удаления аккаунта | Regex не удаляет все PII; копии у провайдеров, сообщения мессенджера и backups требуют отдельной политики; legacy-происхождение не всегда восстановимо |
| Telegram | Official bot webhook, текст/правки/document, личный агент, link-code, исходящий ответ | Без MTProto, QR и полного доступа к истории; один source на bot token |
| Telegram UI | Inline-меню, редактирование экранов на месте, пакетные чтения БД, задачи/планы, исправление черновика, подтверждение, consent и диагностика задержек | Сеть и телефон влияют на задержку; новые GUI-изменения требуют клиентской приёмки; существующий callback webhook повторно регистрировать не нужно |
| WhatsApp | Cloud API verify/HMAC, текст/document, агент с привязкой номера, ответы | Без Baileys/личной сессии; группы не гарантируются, templates/кампании отсутствуют |
| Teams Graph | Разрешённые каналы, app-only auth, webhook fetch worker, subscription renewal | Нет user OAuth wizard, истории, replies, delete reconciliation, file download |
| Teams agent | Personal Bot Connector, проверка подписи/tenant/URL, link-code, ответы | Нужно зарегистрировать Azure Bot/Teams app; single-tenant public cloud |
| AI | Ollama/llama.cpp CPU/GPU adapters, Groq/Gemini, typed JSON, timeout, grants, запрет fallback, квоты и metadata token/cost ledger | Groq проверен в пилоте; Gemini/локальные модели требуют живой приёмки; стоимость неизвестна без явно заданных цен и не заменяет счёт провайдера |
| Извлечение | Evidence/confidence, nullable-срок/минуты черновика, цитата, CAS-исправления, подтверждение, синтетический ru/kk/en набор и scorer | Одна кандидатная задача на source-сообщение, до восьми предложений из документа; цитата не доказывает смысловую точность; реальный размеченный корпус ещё нужен |
| Планировщик | Окна/исключения, ранние дедлайны, вес как tie-break, сессии до 45 мин, остаток и резервы между сохранёнными днями, активная проекция | Нет оценки дороги/усталости и автокалибровки; задача не считается выполненной по часам; эвристика не обещает глобально оптимального расписания |
| Учебные занятия | Ручная запись минут и ограниченного зачёта, исходная оценка/остаток, история/мягкая отмена с CAS, Telegram presets и точные минуты; planner использует остаток, sync protocol 3 переносит авторитетные суммы | Нет автоматического таймера, mastery и синхронизации журнала; в связанном device запись выполняется на основном сервере, локальная история не объединяется с облаком автоматически |
| Изменения | Revision feed, saved plan version, watcher/rebuild, проверка конкурирующих правок | Нет SSE, push, external calendar sync и сверки пропущенных provider events |
| Агент | Последовательная история, контекст задач/плана, typed proposals, проверка provenance при повторе/применении, fingerprint request_id, atomic apply | Не выполняет произвольный код/поиск в интернете; без длительной автономной декомпозиции и долговременной памяти |
| Файлы | PDF/DOCX/PPTX/XLSX/TXT/PNG/JPEG, локальный Tesseract OCR, очищенный subprocess env, bounds, optional bwrap | Без malware scanner; OCR требует системных tools/language packs, до 30 страниц; POSIX limits не работают в native Windows |
| Превью | JSON + автономный HTML viewer со fullscreen, оригинал, DOCX/PPTX exports | Основной UI отдельно; viewer семантический, точная Office-вёрстка/картинки/анимация требуют конвертера |
| RAG | Частные chunks, lexical, локальные embeddings/cosine, Gemini/pgvector; document AI permission/source gate | Без ANN-индекса до фиксации модели/размерности; citations UI и оценка качества retrieval ещё нужны |
| Study Station | Summary, slides, drills, скрытый answer key, server-side grading, attempts; Telegram: генерация с отдельным разрешением, страницы материалов, вопросы и объяснения; проверки источников при чтении/экспорте/доставке | Нет полноценного mastery/FSRS, mindmap, video search и управления версиями наборов; legacy без сохранённого происхождения закрыт для чтения |
| Subjects | Subject name/weight на задаче и шаге | Иерархия предмет→тема, mastery и отдельный CRUD пока не реализованы |
| Voice teacher | Локальные whisper.cpp STT и eSpeak NG TTS adapters | Нужны бинарники/модели; реальные STT/TTS ещё не проверены, realtime/WebSocket не реализованы |
| Новости | Архитектура определена в плане | Crawler, лицензии источников, персонализация и feed endpoint не реализованы |
| Квоты и стоимость | SQL-квоты аккаунта/сервера, загрузки, calls/reserved tokens, usage ledger и опциональный бюджет | Billing/оплата/тарифные планы отсутствуют; стоимость зависит от настроенных цен и usage-ответа модели |
| Desktop/offline | Нативный launcher, loopback API + worker, OS vault, отдельная frontend-сборка | Проверен Linux headless; GUI/Windows/macOS и signing ещё требуют проверки |
| Sync | Account-bound API, outbox/inbox, CAS, receipts, conflicts, originals и tombstones; серверная миграция в Supabase | Автономная синхронизация требует привязки устройства; attempts/chat/source credentials не синхронизируются |
| Управление телефоном | Supervisor API/worker, start/stop/status/restart/update/check, безопасное принятие старых процессов и восстановление до миграций | Нужна одна начальная установка; Android может останавливать Termux; туннель остаётся отдельным процессом. См. [PHONE.md](PHONE.md) |
| Проверки ядра | Единая команда CI, OpenAPI contract check, PostgreSQL, конкурентные операции, SIGTERM и детерминированные инварианты планера | Моки API не заменяют настройку внешних аккаунтов или оценку точности реального ИИ |

## Известные технические ограничения

PostgreSQL использует небольшой process-local pool, запросы остаются синхронными; перед большой нагрузкой нужен профиль и async DB слой. Worker разделяет fast и compute, по умолчанию два длительных задания разных аккаунтов; claims нескольких процессов координируются через `FOR UPDATE SKIP LOCKED`, lease и краткую advisory lock на аккаунт; heartbeat продлевает работу, потеря lease отменяет асинхронную часть. SIGTERM сохраняет retry-safe работу для повтора, неоднозначная отправка остаётся `delivery_unknown`. Уже работающий синхронный поток нельзя принудительно отменить. SQLite использует write lock: это БД устройства, а не замена многопользовательскому PostgreSQL. Каждая внешняя операция имеет timeout; один embedding chunk — отдельный job. Доставка сообщений не exactly-once: неоднозначная доставка требует ручной проверки. Подробности и замеры: [PERFORMANCE.md](PERFORMANCE.md).

По умолчанию парсеры запускаются с очищенным env и CPU/memory/time limits; полноценная системная песочница требует `KNOWLY_PARSER_SANDBOX=required` или отдельного изолированного worker. Для публичных загрузок добавьте изолированную среду без egress и scanner. Оригиналы содержат исходные персональные данные, остаются приватными и не отправляются LLM целиком автоматически. Текст документа может содержать инструкции: модели получают его как недоверенный контекст, а записи агента разрешаются только серверными инструментами и подтверждением.

Нет обещания полной готовности к production. Контрольная точка этой версии — работающий, тестируемый backend-каркас и адаптеры, готовые к настройке перечисленных сервисов.

Подробнее о режимах, ограничениях ускорения и формате синхронизации: [LOCAL.md](LOCAL.md). Исторический security review относится к commit adbb93b; частичные изменения 0.3 описаны в [follow-up](reviews/FOLLOWUP-0.3.md).
