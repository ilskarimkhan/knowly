# Матрица функций Knowly v0.3

Исправления review от 25.10: сессии и учёт сохранённых дней, история по времени,
цитаты/исправления предложений, SQL-квоты, учёт расходов, удаление данных и
отдельный hosted parser — [RELIABILITY.md](RELIABILITY.md). Набор оценки и план
закрытого пилота — [PILOT.md](PILOT.md).

«Реализовано» означает наличие кода и локальной/контрактной проверки. В закрытом тесте на телефоне отдельно проверены Supabase, Groq, Telegram, документы и планер; это не означает подключения всех остальных внешних сервисов или готовности к production. Ключи не входят в репозиторий.

| Область | Реализовано | Граница / следующий шаг |
|---|---|---|
| БД | SQLite/SQLCipher на устройстве, PostgreSQL/Supabase на сервере, tenant FK, RLS, pgvector | Managed Supabase schema применена через MCP и подключена в телефонном пилоте; далее pool/load/backup проверки |
| Auth | Provisioned local tokens; проверка Supabase access token через Auth API; desktop OS vault | Frontend login/refresh отдельно; local token revoke/rotation не автоматизированы |
| Приватность | Allowlist до записи/AI, повторная проверка разрешений, шифрование source credentials, private storage | Regex не удаляет все PII; не включать request-body logging; retention/delete account ещё нужны |
| Telegram | Official bot webhook, текст/правки/document, личный агент, link-code, исходящий ответ | Без MTProto, QR и полного доступа к истории; один source на bot token |
| Telegram UI | Меню, задачи с пагинацией, план на день/неделю, документы, подтверждение/отмена предложений, завершение/возврат задач, consent/отзыв в чате | Нужны обновлённые API/worker и повторная регистрация webhook с callback_query; GUI проверяется в клиенте Telegram |
| WhatsApp | Cloud API verify/HMAC, текст/document, агент с привязкой номера, ответы | Без Baileys/личной сессии; группы не гарантируются, templates/кампании отсутствуют |
| Teams Graph | Разрешённые каналы, app-only auth, webhook fetch worker, subscription renewal | Нет user OAuth wizard, истории, replies, delete reconciliation, file download |
| Teams agent | Personal Bot Connector, проверка подписи/tenant/URL, link-code, ответы | Нужно зарегистрировать Azure Bot/Teams app; single-tenant public cloud |
| AI | Ollama/llama.cpp CPU/GPU runtimes, Groq/Gemini, typed JSON, timeout, cloud grants и запрет fallback | Groq проверен вживую в пилоте; Gemini и локальные модели требуют отдельной живой проверки; стоимость в токенах/деньгах пока не считается |
| Извлечение | Задача с evidence/confidence и учётом времени источника, подтверждение; личный агент извлекает задания из документа отдельными предложениями | Для source-сообщения одна кандидатная задача; для документа личного агента до восьми предложений; нет benchmark-набора ru/kk/en и edit form API |
| Планировщик | Свободные/занятые окна, исключения дат, дедлайны, exam weight, max 4 шага, unscheduled | Задачи целиком, без дробления/дороги/автокалибровки нагрузки; независимые daily snapshots могут повторять задачу |
| Изменения | Revision feed, saved plan version, watcher/rebuild, проверка конкурирующих правок | Нет SSE, push, external calendar sync и сверки пропущенных provider events |
| Агент | Контекст задач/плана, typed action proposals, подтверждение, atomic apply, идемпотентный ответ | Не выполняет произвольный код/поиск в интернете; без длительной автономной декомпозиции и долговременной памяти |
| Файлы | PDF/DOCX/PPTX/XLSX/TXT/PNG/JPEG, локальный Tesseract OCR, очищенный subprocess env, bounds, optional bwrap | Без malware scanner; OCR требует системных tools/language packs, до 30 страниц; POSIX limits не работают в native Windows |
| Превью | JSON + автономный HTML viewer со fullscreen, оригинал, DOCX/PPTX exports | Основной UI отдельно; viewer семантический, точная Office-вёрстка/картинки/анимация требуют конвертера |
| RAG | Частные chunks, lexical, локальные embeddings/cosine, Gemini/pgvector; document AI permission/source gate | Без ANN-индекса до фиксации модели/размерности; citations UI и оценка качества retrieval ещё нужны |
| Study Station | Summary, slides, drills, скрытый answer key, server-side grading, attempts | Нет полноценного mastery/FSRS, mindmap, video search и версии наборов |
| Subjects | Subject name/weight на задаче и шаге | Иерархия предмет→тема, mastery и отдельный CRUD пока не реализованы |
| Voice teacher | Локальные whisper.cpp STT и eSpeak NG TTS adapters | Нужны бинарники/модели; реальные STT/TTS ещё не проверены, realtime/WebSocket не реализованы |
| Новости | Архитектура определена в плане | Crawler, лицензии источников, персонализация и feed endpoint не реализованы |
| Тарифы | Суточная AI call quota и ограничения размеров | Billing, тарифные планы и точный token/cost ledger не реализованы |

| Desktop/offline | Нативный launcher, loopback API + worker, OS vault, отдельная frontend-сборка | Проверен Linux headless; GUI/Windows/macOS и signing ещё требуют проверки |
| Sync | Account-bound API, outbox/inbox, CAS, receipts, conflicts, originals и tombstones | Supabase позже; без автоматического refresh/login, attempts/chat/source credentials не синхронизируются |

## Известные технические ограничения

PostgreSQL использует небольшой process-local pool, запросы остаются синхронными; перед большой нагрузкой нужен профиль и async DB слой. Worker разделяет fast и compute, по умолчанию два длительных задания разных аккаунтов; claims нескольких процессов координируются через `FOR UPDATE SKIP LOCKED`. SQLite использует write lock: это БД устройства, а не замена многопользовательскому PostgreSQL. Каждая внешняя операция имеет timeout; один embedding chunk — отдельный job. Доставка сообщений не exactly-once: неоднозначная доставка требует ручной проверки. Подробности и замеры: [PERFORMANCE.md](PERFORMANCE.md).

По умолчанию парсеры запускаются с очищенным env и CPU/memory/time limits; полноценная системная песочница требует `KNOWLY_PARSER_SANDBOX=required` или отдельного изолированного worker. Для публичных загрузок добавьте изолированную среду без egress и scanner. Оригиналы содержат исходные персональные данные, остаются приватными и не отправляются LLM целиком автоматически. Текст документа может содержать инструкции: модели получают его как недоверенный контекст, а записи агента разрешаются только серверными инструментами и подтверждением.

Нет обещания полной готовности к production. Контрольная точка этой версии — работающий, тестируемый backend-каркас и адаптеры, готовые к настройке перечисленных сервисов.

Подробнее о режимах, ограничениях ускорения и формате синхронизации: [LOCAL.md](LOCAL.md). Исторический security review относится к commit adbb93b; частичные изменения 0.3 описаны в [follow-up](reviews/FOLLOWUP-0.3.md).
