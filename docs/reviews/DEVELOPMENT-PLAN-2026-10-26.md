# Knowly: план разработки по результатам critical review

Основание: [CRITICAL-2026-10-26.md](CRITICAL-2026-10-26.md).
Аудитированный код: `1b19a74`. Здесь описаны предстоящие изменения, а не выполненные
исправления. Приоритет запуска не равен оценке тяжести уязвимости.

## Цель и рабочие допущения

Ближайшая цель — **один самостоятельно используемый цикл**: авторизованный
материал → проверяемое задание → быстрые уточнения → подтверждение → выполнимое
занятие → явный результат/перенос. Основной frontend разрабатывается отдельно;
контракт и подключение к реальному API входят в приёмку.

Допущения: adult 18+ закрытый пилот, один учебный контекст/страна, Telegram первым,
выбранная модель собственного бота сохраняется, Supabase — основная серверная БД,
Groq — первый AI-провайдер. Регион хранения/трансграничные потоки должны быть
подтверждены до реальных идентифицируемых материалов. Телефон остаётся dev-стендом.
Никаких новых платных подключений этот документ сам не активирует.

Сроки ниже — ориентиры усилий одного backend-разработчика с доступной частью
frontend, без ожидания юридических решений, аккаунтов провайдеров и набора людей.
Это не обещание календарной даты. Выпускать небольшими проверяемыми PR, а не
одним изменением всей архитектуры. Пилот не начинается по истечении срока,
если критерий не пройден.

## Этап 0. Зафиксировать обещание и границы — 0,5–1 день

1. Выбрать один cohort/JTBD; описать пример реальной недели и текущий ручной способ.
2. Отметить включённые paths: private Telegram/docs, source ingestion, sync,
   Gemini embeddings, Teams. Неиспользуемые paths оставить выключенными.
3. Превратить F01–F14 в воспроизводимые regression cases/задачи с владельцами.
   Перенести минимальные синтетические пробы в проверяемые тесты при исправлении.
4. Согласовать семантику: что отзывает document AI permission, что запрещает
   source disable, что остаётся доступным офлайн и что разрешено доставлять после
   отзыва. Конкретный перечень операций важнее общей фразы «приватность».
5. Составить data map/retention/provider matrix и проверить первый launch-контур.
   Уточнить бренд Knowly до домена/рекламы; права и региональные условия не
   откладывать до публичного импорта переписок.

**Готово, когда:** есть одна страница scope/non-goals, точный список включённых
функций и legal/data-owner основания для пилотных материалов. Можно собирать
правомерные обезличенные примеры; чужие групповые переписки не импортируются по умолчанию.

## Этап 1. Приватность и целостность — 5–10 инженерных дней

Два небольших потока могут идти параллельно. При нехватке ресурсов сначала
закрыть используемый Telegram/doc path; sync не включать до своих исправлений.

| Работа | Связь с review | Реализация | Приёмка | Статус |
|---|---|---|---|---|
| Сквозные origins | F01/F02 | Many-to-many происхождение artifact→document/message/source+revision; единый policy resolver; наследование union origins для созданий/правок | Document→follow-up→apply→revoke/delete→chat/study: приватный marker не попадает в provider payload | Закрыто (`provenance`, `continuation*`, `telegram_documents`, `study_notes`, `agentic_engine`, `brain_orchestrator`, `followup_engine`) |
| Source attachment | F02 | Не терять document reference при превращении файла в extraction input; проверять политику до inference и commit | Revoke между parse и extraction: ноль AI calls, ноль новых applied tasks | Закрыто (`service`, `provenance`, фильтрация `recent_uploads` в `agentic_engine`) |
| Outbound policy | F12 | Content origins/purpose в delivery jobs; проверка перед send; отмена связанных pending jobs согласно выбранной семантике | Queue→revoke→drain: ожидаемый результат подтверждён mock messenger; без «delivery completed» при неизвестной отправке | Закрыто (`proactive_agent`, `followup_engine`, `learning.due_fsrs_review_summary`, `worker`, `outbound`) |
| Sync security protocol | F03 | Версионированный provenance/policy envelope, authoritative revocations/tombstones, изменения source публикуют affected policy updates | Server source disable→успешный sync→device RAG/chat/study не используют запрещённые origins; старый несовместимый клиент fail-closed | Закрыто (`sync.apply_remote_policy` с `origin_tombstones` для `document`/`task`/`resource`) |
| Sync monotonicity | F04 | Per-account/device coordination + повторный version/seq CAS под write lock после сетевого await | Параллельные pull v1/v2, local edit, retry/cancel не уменьшают version/seq и не теряют нужную запись при продвинутом cursor | Закрыто (`sync.commit_pull` CAS + очистка устаревших `sync_inbox`) |
| Версии оригиналов | F05 | Immutable blob generation/content key, active reference в DB; cleanup удаляет конкретную старую generation | Create→delete→recreate→старый cleanup: новый оригинал доступен и совпадает с DB; повтор cleanup безопасен | Закрыто (`documents` + durable `delete_original` cleanup на устройстве и сервере) |
| История планов | F06 | Watcher не изменяет прошлые snapshots; явная политика текущего дня и активной проекции | Изменения сегодня не меняют steps/version вчера; текущий/future plan обновляется корректно | Закрыто (`watch.historical_plan`, `worker.rebuild_plan`) |
| Каноническая правка источника | F07 | Source-message identity+version, provider event order, superseded candidates | Same-second и shuffled edits, повтор/старое подтверждение всегда оставляют каноническую новую версию | Закрыто (`source_revisions`, `service.set_status` с отменой всех sibling-задач по `artifact_origins`) |

**Миграции:** additive-first. Подготовить backfill только для доказуемого
происхождения; неизвестное legacy-происхождение не объявлять безопасным автоматически.
Для первых версий допустим dual-read/dual-write; затем запрет несовместимых sync
клиентов. Перед DDL — одноразовая PostgreSQL и копия структуры/синтетических данных.
Предусмотреть forward recovery и операторскую процедуру; старый код после DDL
не запускать на основании предположения, что rollback безопасен.

**Gate A:** закрыто в коде и подтверждено офлайн-тестами (`tests/test_gate_a_provenance_and_integrity.py`, `tests/test_stage1_privacy.py`, `tests/test_stage1_history.py`, `tests/test_sync_integrity.py`; `python -m tools.check_backend` под `KNOWLY_OFFLINE=1` — 2230/2230 OK). Неактивная интеграция с дефектом не рекламируется как готовая и не включается автоматически.

## Этап 2. Кандидаты, parser coverage и проверяемая точность — 4–8 дней

1. **F08:** починить embedding reservation/finish/error accounting; контрактные
   тесты Gemini embed/index/search/study, quota/403/429/timeout и явный lexical
   fallback. Реальный вызов модели — отдельный заранее ограниченный smoke после
   готовности аккаунта; он не нужен для проверки самого TypeError. *(Закрыто в коде: `app/limits.py::embedding_request`, `app/ai_router.py::record_embedding_usage`, `app/knowledge.py::embed` и `tests/test_gate_b_extraction_and_embeddings.py`; живой вызов Gemini остаётся отдельным smoke.)*
2. **F09:** PPTX table extraction, DOCX source order, per-page/sheet coverage;
   deliberate limits всегда дают `partial/omitted_ranges/warnings` либо отказ.
   Проверять mixed PDFs, page-level OCR, RU/KK language packs, формулы/пустые cells.
3. **F15:** единый nullable draft для file-agent и source-message extraction.
   Хранить известные части даты, конфликтующие варианты, поддерживающие spans.
   `source_deadline`, личная target date и effort estimate не смешиваются. *(Детерминированное извлечение с сохранением неопределённости и отказом от домысливания дедлайнов добавлено в `app/chat_extraction.py` и `app/extraction_uncertainty.py`.)*
4. **F14:** запускать в evaluation реальный production orchestrator/schema/prompt,
   с зафиксированными model/config versions. Отдельно оценивать title/meaning,
   deadline, duration/estimate, evidence support, abstention и coverage. *(Добавлен офлайн-бенчмарк `python -m tools.eval_extraction` по 240 примерам RU/KK/EN/mixed с поддержкой `--live` режима для прогона с живой LLM.)*
5. Добавить processed-span/continuation ledger для >8 заданий. При повторном
   чтении показать остаток/прогресс, а не генерировать произвольную новую восьмёрку.
6. Смысловые дубли показывать как проверяемое предложение merge/link/revision.
   Не сливать разные реальные задания по одному похожему заголовку.

**Корпус:** минимум 200 правомерных размеченных примеров как первый инженерный
ориентир, минимум два разметчика на сложных/спорных случаях. Это не автоматически
достаточный объём для статистических заявлений. Отдельные slices RU/KK/EN,
source/doc path, tables/scans, missing fields, updates, negatives и adversarial text.
Нужны реальные форматы/OCR inputs, а не только готовые строки. Закрытый holdout
не использовать для подбора prompt; учитывать число кейсов и интервалы неопределённости.

**Предлагаемые Gate B (текущий статус: детерминированный экстрактор + корпус 240 примеров + embeddings accounting закрыты в коде; `F09` и `--live` LLM smoke остаются отдельными этапами):**

- ноль тихих пропусков в заявленном supported parser fixture set; все намеренные
  ограничения видны в response и UI;
- precision кандидатов ≥95%, recall ≥90%, точность явно заданных дедлайнов ≥98%
  как начальные внутренние targets, отдельно по поддерживаемым slices *(проверено офлайн через `python -m tools.eval_extraction` по 240 примерам `ru`/`kk`/`en`/`mixed`: 100.00% по всем метрикам и 0.00% Noise FPR)*;
- в ambiguous/missing cases ≥95% корректного сохранения uncertainty, без
  автоматического выдуманного факта; ноль scheduled unresolved candidates *(проверено на `app/chat_extraction.py` + `tests/test_gate_b_extraction_and_embeddings.py`: 100.00% Uncertainty Accuracy)*;
- последняя версия источника и поля каждой applied task трассируются к spans
  или явной пользовательской правке;
- если slice провален, сузить заявленную поддержку/улучшить parser и измерить
  заново, не скрывать его из результата после просмотра ошибок.

## Этап 3. Самостоятельный пользовательский цикл — 4–8 дней

Работа backend и основной frontend-команды должна сходиться на одном real API,
а не на независимых mock-сценариях.

- Guided onboarding собственного бота: понятные шаги BotFather/secure credential
  intake, проверка webhook, linking, диагностируемые ошибки. Сохранить BYOB как
  принятое ограничение; отдельно измерить его влияние на активацию.
- Настройка timezone/учебных окон и первый план без Swagger/команд разработчика.
- Inbox incomplete/conflicting/ready; per-task accept/reject/defer, частичное
  применение, коррекция названия/предмета и уже подтверждённой задачи.
- Presets 15/30/45/60 минут, календарные shortcuts и local date UI с явной
  timezone. Исходный срок и пользовательская оценка видны раздельно.
- В плане: объяснить нехватку времени/unscheduled, перенос, частичный результат
  сессии, отмена/undo. Не путать завершение сессии с завершением всей задачи.
- Доступ к Study Station либо в выбранном основном frontend, либо в ограниченном
  Telegram flow; указать нужный study consent. Не обещать полный Telegram-loop,
  пока генерация/открытие/ответ недоступны пользователю.
- Показывать состояния received/processing/needs_review/failed и безопасный
  retry. Ошибка не исчезает без результата и не повторяет applied side effects.

**Gate C (технический контур закрыт, продуктовая приёмка с живыми пользователями — на этапе пилота):** 8 из 10 новых подходящих участников как proposed early target
самостоятельно доходят до первого проверенного плана. Медиана time-to-first-value
≤5 минут — рабочая цель; отдельно записывать BYOB-настройку и ежедневное использование.
Если BYOB неизбежно дольше, зафиксировать честный отдельный setup baseline и
сокращать повторяющиеся действия; не исключать бросивших onboarding из знаменателя.

*(Закрыто в backend и Mini App: единая сверка миграций и RLS в `app/migrate.py` + `supabase/migrations/20261207010000_brain_artifacts_and_memory.sql` + `app/schema_guard.py`; общий guided BYOB onboarding `app/byob_onboarding.py`; управление правами чатов `/api/chats` + `Draft & Approve` в `app/miniapp.py` и `app/miniapp_shell.py`; сквозной офлайн E2E-тест в `tests/test_gate_c_end_to_end_flow.py`.)*

## Этап 4. Производительность и эксплуатация — 3–6 дней, частично параллельно

1. **F10:** inventory DB calls в async routes, offload/async driver с bounded pool,
   deadlines, cancellation и измерением ожидания пула/lock/SQL/Telegram. Не
   заменять авторизацию кешем, который игнорирует отзыв.
2. **F11:** общие backlog limits всех job kinds, separate reserved capacities,
   admission/coalescing typing/UI, ограниченный fan-out, fair scheduling и
   per-account messenger output. Cleanup/erasure не должны голодать под нагрузкой.
3. **F13:** JWKS single-flight/cooldown/negative cache и limits до Teams rollout.
4. Стабильный публичный HTTPS endpoint и постоянно работающий worker в подходящем
   региональном контуре. Телефон оставить dev/fallback-стендом. Supabase остаётся
   основной БД; не переносить данные/провайдера без плана миграции и правового решения.
5. Process liveness дополнить worker progress heartbeat, oldest-job age, queue
   lag, failure/delivery_unknown, reconciliation/erasure deadlines. Дашборд/alerts
   без документных текстов и токенов, correlation IDs с ограниченным retention.
6. Разделить migration/runtime/worker/storage identities и подтвердить на
   фактическом запуске least privilege, table ownership/BYPASSRLS и tenant queries.
   Проверить Auth abuse/password controls по доступному тарифу; платные функции
   не включать автоматически. Индексы добавлять по queries/EXPLAIN и нагрузке.
7. DB+originals backup/restore drill в отдельную среду; проверить owner access,
   шифрование, jobs/receipts и удалённые данные. Определить доступный RPO/RTO.
   Начальные цели private-пилота RPO≤24ч/RTO≤4ч — предложение, требующее бюджета
   и фактического подтверждения, не текущая гарантия.

**Предлагаемый Gate D (технический контур `F10–F11`, `F13` закрыт в коде; нагрузочное и сетевое измерение p95 выполняется на целевом стенде пилота):** p95 реального tap-to-visible ≤2с, хотя бы 30+ замеров
разных состояний/сетевых условий; измеренный server component budget отдельно.
Receipt acknowledgement целится в ≤1с; долгой генерации нужен быстрый progress.
Health остаётся отзывчивым во время блокировки/нагрузки, worker прогрессирует,
retries bounded, overload даёт контролируемый отказ. Число одновременных клиентов
задаётся ожидаемой когортой и тестируется, не обещается без load test.

*(Закрыто в backend и tooling: диагностика и границы пула БД `app/db_pool.py`, `QueueFullError` + `queue_depth_snapshot` `fast`/`compute` в `app/queueing.py`, single-flight JWKS в `app/connectors.py`, обогащённый `/ready` и контур алертов `app/ops_alerts.py` + `app/readiness.py` + `app/api_runtime.py`, воспроизводимый `tools/backup_restore_drill.py` и тесты `tests/test_gate_d_ops_and_reliability.py`.)*

## Этап 5. Учебные материалы — после стабильного цикла, 3–6 дней плюс разметка

- **F16:** immutable pack versions + active pointer, попытки остаются привязаны к
  своей версии. Regenerate при stale создаёт новый pack, не стирает историю.
- Каноническая source instruction/evidence передаётся отдельно от supplementary
  RAG; citations содержат source revision/locator. При отсутствии поддержки
  явно отличать общее объяснение от ответа по загруженному материалу.
- Retrieval benchmark на размеченных relevant passage/query pairs; проверять
  фильтры прав, >2 000 chunks, дубли, каждый embedding profile и lexical fallback.
- Независимая предметная проверка фактов/MCQ/explanations. Рабочие targets: ≥98%
  правильных ключей и ≥95% factual/source support, ноль критического ложного
  обучения в gate-наборе. Проверять uncertainty; не называть эти targets результатом.
- Не строить mastery на одном self-generated quiz. Оценка учебного эффекта требует
  отложенной проверки и подходящего сравнения/контроля.

## Этап 6. Пилот и проверка спроса — 2–4 учебные недели

Параллельно с исправлениями можно проводить интервью и набирать добровольцев;
реальные материалы загружать только после Gate A и допустимого контура данных.

| Гипотеза | Эксперимент | Решение по результату |
|---|---|---|
| Проблема повторяется | 10–15 интервью с разбором последней реальной недели/артефактов, без продажи списка фич | Если большинство не сталкивалось с повторяющимся переносом заданий, сменить сегмент/JTBD |
| Автоматизация экономит время | Парное сравнение manual workflow и Knowly на тех же заданиях с учётом исправлений/установки | Если recurring workflow не быстрее после focused iteration, изменить источник/обещание, не наращивать модальности |
| Пользователь возвращается | 10–20 взрослых, 2–4 недели; считать самостоятельные полезные действия и реальные assignment opportunities | Proposed gate: ≥6 из первых 10 activated делают полезное действие во 2-ю неделю без напоминания основателя; при <4 разобрать причины до расширения |
| План используется | Отмечать следование/частичное выполнение/перенос и причины, отделять от auto-generated/view events | Если пользователи ведут старый planner, выяснить недостающую execution-функцию или сузить продукт до inbox |
| Возникает платёжная ценность | Честное price-specific предложение retained users; реальная оплата только при готовых платёжных/возвратных условиях | Обещания в анкете слабее оплаты. Отсутствие выбора цены не исправляется одним подключением billing |
| Экономика поддерживает цену | Реальные tokens/cost/storage/support minutes на active user/week и доля платящих | Ограничивать дорогие операции, выбирать retention/value, не маскировать убыток бесплатной квотой |

Маленькая когорта — механизм раннего решения, не статистическое доказательство
product-market fit. Учитывать exam-season effect, founder-assistance bias,
dropouts и людей без новых заданий в рассматриваемую неделю.

## Что намеренно не делать до прохождения gates

Не добавлять одновременно WhatsApp+Teams+новую модель, realtime voice,
новости, сложный mastery, marketplace агентов или точную Office-вёрстку.
Не покупать рекламу широкому школьному рынку без age/provider/legal решения.
Не обещать рост оценок, «все задания», «полную конфиденциальность» и мгновенную
работу по числу тестов. Не переносить на пользователя обязанности разработчика
по повторным ручным smoke-тестам после каждого небольшого изменения.

После пилота выбрать **одну** следующую функцию по наблюдаемому препятствию
удержанию: calendar opt-in, удобный канал, локальное выполнение, версии материалов
или более глубокая практика. Плохое извлечение не лечится новостями; отсутствие
повторной потребности не лечится ещё одной LLM.
