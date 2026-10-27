# Этап 4, блок 4: готовность БД и состояние worker

Дата: 27.10.2026. Продолжение [DB deadlines](DB-DEADLINES-2026-10-27.md).

## Поведение API

`GET /health` остаётся liveness без БД. Недоступность Supabase не должна сама
по себе вызывать бесконечные перезапуски работающего API.

Новый публичный `GET /ready` возвращает HTTP 200 только при готовности основных
таблиц/колонок БД и требуемого worker; иначе HTTP 503. Тело содержит только
status/database/worker, без исключений, DSN, путей, аккаунтов и process IDs.
Ответ имеет Cache-Control: no-store. Проверка не вызывает ИИ или мессенджеры.

Проверка SELECT-only не создаёт файл, папку, БД или схему, даже для SQLite/SQLCipher.
Отсутствие файла, основных таблиц или служебной миграции означает not_ready.
Вызов ограничен двумя секундами для HTTP-клиента. В каждом API event loop есть
не более одного физического probe: при таймауте он не отменяется и не заменяется
новым, пока реально не завершится. Результат переиспользуется до одной секунды.
Ingress guard и общий bounded offload продолжают действовать. Это защищает БД
от накопления проверок, но не принудительно убивает зависший Python thread.

Для server worker требуется по умолчанию; device по умолчанию может работать
без него. `KNOWLY_REQUIRE_WORKER=1` или `0` явно задаёт режим. Неверное значение
даёт not_ready. Это проверка ядра, а не успешности Groq/Gemini/Telegram или всех
бизнес-сценариев. SELECT probe не доказывает каждое разрешение на запись.

## Сигналы worker

Worker раз в пять секунд сохраняет служебный heartbeat в общей БД. Для
сопоставления API и worker используется `KNOWLY_DEPLOYMENT_ID` (default `default`,
1–64 символа A–Z/a–z/0–9/_.-). Если API имеет корректный KNOWLY_BUILD_REVISION,
принимаются только worker той же сборки. Настройки должны совпадать у процессов;
для разных установок с одной БД следует задавать разные deployment IDs.

Проверяется не только heartbeat, но и активность каждого consumer: fast, service,
каждого compute-слота и watcher. Активность обновляется после успешного опроса
очереди, claim, подтверждённого продления lease, сохранения результата/failure
receipt и успешного watcher tick. Неудачный DB-вызов не создаёт успешный сигнал.
Completed/failed counters увеличиваются лишь при обновлении своей живой lease.

Heartbeat старше 30 секунд считается stale. Consumer без активности более
90 секунд делает свежий процесс degraded. Readiness требует хотя бы одного
полностью готового worker для deployment/build; другие устаревшие экземпляры
не блокируют здоровую реплику. Абсолютное время берётся из БД, а возраст активности
передаётся как monotonic offset, чтобы не полагаться на одинаковые часы API/worker.

При штатной остановке записывается stopped marker. Поздняя запись heartbeat
не может оживить остановленный instance; новый запуск получает новый instance ID.
При аварии/недоступности БД остановка определяется по TTL. `--once` не объявляет
себя постоянно готовым worker. Старые служебные записи удаляются после 24 часов.

`GET /api/runtime/diagnostics` требует обычную авторизацию и теперь возвращает
worker_heartbeat: число ready/degraded/stale/stopped/wrong_build экземпляров,
возраст сигнала и состояния/counters обработчиков выбранного экземпляра.
Instance IDs, hostnames, PIDs, source/user/job IDs, payload и текст ошибок не
возвращаются. Чтение ограничено 128 последними экземплярами deployment с флагом
truncated; число обработчиков и размер сохранённого JSON также ограничены.

Lease renewal доказывает жизнь обработчика и владение заданием, **не продвижение
вычислений внутри модели**. Пока lease обновляется, completed counter может не
расти. Readiness не обещает выдачу ответа, отсутствие ошибок данных или общий
request deadline; внешний provider и реальные задержки проверяются отдельно.

## База и развёртывание

Миграция `20261027182331_knowly_worker_health.sql` добавляет worker_heartbeats с
индексом deployment/seen_at. В таблице только случайный process instance ID,
сборка, время и служебные числовые состояния — пользовательских материалов нет.
В Supabase включены RLS, REVOKE для PUBLIC/anon/authenticated и запретительная
политика. Таблица не входит в пользовательскую синхронизацию и журнал обучения.
Основа ограничений: [Supabase RLS](https://supabase.com/docs/guides/database/postgres/row-level-security).

Миграция применена к проекту komgscpsbbdceldjuvgh через Supabase MCP. Проверены:
RLS=true, anon/authenticated SELECT=false, restrictive policy существует. Новых
security advisories не появилось. Сохранилось прежнее предупреждение Auth:
[Leaked Password Protection Disabled](https://supabase.com/docs/guides/auth/password-security#password-strength-and-leaked-password-protection).
Настройки Auth и платные функции в этом блоке не менялись.

Для другой БД сначала выполнить штатный app.migrate, затем обновить API и worker.
Для SQLite схема добавляется при обычном запуске приложения, но не через /ready.
Docker/supervisor liveness не переключён на dependency-sensitive readiness:
маршрутизация/мониторинг могут проверять /ready отдельно. Новых зависимостей нет.
Код не обновляет Galaxy A51 автоматически; реальный worker телефона этой средой
не проверен. В рабочую БД не записывались фиктивные тестовые heartbeats.

## Проверки

`tools.check_backend`: lint, формат, OpenAPI, 644 обнаруженных теста —
482 успешных локально, 162 отложены до PostgreSQL job; desktop smoke прошёл.
Точная PostgreSQL-команда CI отдельно выполнена в одноразовой БД: 162/162 успешно.

Новые сценарии: отсутствие файла/схемы без DDL, encrypted profile и неверный ключ,
missing/stale/degraded worker, deployment/build isolation, stop fencing,
single-flight после HTTP timeout, lease без ложных completed, реальный дочерний
worker → SIGTERM → новый worker, PostgreSQL clock и недоступность таблицы client roles.
Ни платные модели, ни сообщения реальным пользователям в проверках не использовались.

Далее: справедливое распределение очереди между аккаунтами и общий лимит исходящих
сообщений. Реальная нагрузка, Gate D, least-privilege identities и восстановление
backups остаются отдельными пунктами этапа 4.
