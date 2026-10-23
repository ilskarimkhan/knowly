# Матрица функций Knowly v0.2

«Реализовано» означает наличие кода и локальной/контрактной проверки. Это не означает, что внешний аккаунт уже подключён. Реальных ключей и проектов при разработке не было.

| Область | Реализовано | Граница / следующий шаг |
|---|---|---|
| БД | SQLite dev, PostgreSQL driver, Supabase migration, tenant FK, RLS, pgvector | Managed Supabase ещё не создан; нужен pool, нагрузочная проверка и backup/restore |
| Auth | Provisioned local tokens; проверка Supabase access token через Auth API | Frontend login/refresh отдельно; local token revoke/rotation не автоматизированы |
| Приватность | Allowlist до записи/AI, повторная проверка разрешений, шифрование source credentials, private storage | Regex не удаляет все PII; не включать request-body logging; retention/delete account ещё нужны |
| Telegram | Official bot webhook, текст/правки/document, личный агент, link-code, исходящий ответ | Без MTProto, QR и полного доступа к истории; один source на bot token |
| WhatsApp | Cloud API verify/HMAC, текст/document, агент с привязкой номера, ответы | Без Baileys/личной сессии; группы не гарантируются, templates/кампании отсутствуют |
| Teams Graph | Разрешённые каналы, app-only auth, webhook fetch worker, subscription renewal | Нет user OAuth wizard, истории, replies, delete reconciliation, file download |
| Teams agent | Personal Bot Connector, проверка подписи/tenant/URL, link-code, ответы | Нужно зарегистрировать Azure Bot/Teams app; single-tenant public cloud |
| AI | Groq/Gemini HTTP adapters, typed JSON, timeout/error handling, call quota | Проверены mock transport, не live; стоимость в токенах/деньгах пока не считается |
| Извлечение | Задача с evidence/confidence и учётом времени источника, подтверждение | Одна кандидатная задача на сообщение; нет benchmark-набора ru/kk/en и edit form API |
| Планировщик | Свободные/занятые окна, исключения дат, дедлайны, exam weight, max 4 шага, unscheduled | Задачи целиком, без дробления/дороги/автокалибровки нагрузки; независимые daily snapshots могут повторять задачу |
| Изменения | Revision feed, saved plan version, watcher/rebuild, проверка конкурирующих правок | Нет SSE, push, external calendar sync и сверки пропущенных provider events |
| Агент | Контекст задач/плана, typed action proposals, подтверждение, atomic apply, идемпотентный ответ | Не выполняет произвольный код/поиск в интернете; без длительной автономной декомпозиции и долговременной памяти |
| Файлы | PDF/DOCX/PPTX/XLSX/TXT, сигнатуры и zip bounds, subprocess limits | Без malware scanner; PDF сканы требуют OCR; изображения расписания отдельно через Gemini |
| Превью | JSON pages/slides/tables, оригинал, DOCX/PPTX exports | UI fullscreen в отдельном frontend; точная Office-вёрстка/картинки/анимация требуют конвертера |
| RAG | Частные chunks, lexical dev, Gemini embeddings, pgvector cosine retrieval | Без ANN-индекса до фиксации модели/размерности; citations UI и оценка качества retrieval ещё нужны |
| Study Station | Summary, slides, drills, скрытый answer key, server-side grading, attempts | Нет полноценного mastery/FSRS, mindmap, video search и версии наборов |
| Subjects | Subject name/weight на задаче и шаге | Иерархия предмет→тема, mastery и отдельный CRUD пока не реализованы |
| Voice teacher | Архитектура определена в плане | STT/TTS, realtime/WebSocket и voice latency budget не реализованы |
| Новости | Архитектура определена в плане | Crawler, лицензии источников, персонализация и feed endpoint не реализованы |
| Тарифы | Суточная AI call quota и ограничения размеров | Billing, тарифные планы и точный token/cost ledger не реализованы |

## Известные технические ограничения

Запросы PostgreSQL пока синхронные и открывают соединение на операцию. Перед нагрузкой нужен async pool. Worker обрабатывает одну задачу за раз на процесс, несколько процессов координируются через `FOR UPDATE SKIP LOCKED`. SQLite использует write lock и предназначен для разработки. Каждая внешняя операция имеет timeout; один embedding chunk — отдельный job. Доставка сообщений не exactly-once: неоднозначная доставка требует ручной проверки.

Парсеры запускаются с CPU/memory/time limits в отдельном процессе; это не полноценная системная песочница. Для публичных загрузок добавьте изолированную среду без egress и scanner. Оригиналы содержат исходные персональные данные, остаются приватными и не отправляются LLM целиком автоматически. Текст документа может содержать инструкции: модели получают его как недоверенный контекст, а записи агента разрешаются только серверными инструментами и подтверждением.

Нет обещания полной готовности к production. Контрольная точка этой версии — работающий, тестируемый backend-каркас и адаптеры, готовые к настройке перечисленных сервисов.
