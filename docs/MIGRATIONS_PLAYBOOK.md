# Руководство по безопасной миграции базы данных Supabase (Migrations Playbook)

Настоящее руководство определяет строгий протокол верификации, создания резервной копии и применения миграций базы данных для проекта Knowly.

> [!CAUTION]
> **Категорический запрет на прямое применение миграций к рабочей Supabase без проверенной резервной копии:**
> Ни одна миграция не должна выполняться на действующей базе данных без предварительного подтверждения успешного создания и валидации бэкапа. Все миграции должны быть предварительно проверены в изолированной тестовой (disposable) БД.

---

## 1. Реестр миграций репозитория

В репозитории в каталоге [`supabase/migrations/`](file:///c:/Users/ilska/Downloads/knowly/supabase/migrations/) подготовлено **20 миграций**:

| № | Файл миграции | Назначение | Статус в целевой Supabase |
|---|---|---|---|
| 01 | `202610230001_knowly.sql` | Базовая схема: пользователи, сессии, задачи, источники, сообщения, планы | Применена |
| 02 | `202610230002_offline_sync.sql` | Таблицы локальной синхронизации и версионирования | Применена |
| 03 | `20261023163857_knowly_supabase_hardening.sql` | Усиление RLS и ограничений целостности | Применена |
| 04 | `20261025175059_knowly_reliability.sql` | Очереди задач, повторы, аренда заданий (leases) | Применена |
| 05 | `20261026150948_knowly_provenance_integrity.sql` | Сквозное происхождение (provenance) артефактов и документов | Применена |
| 06 | `20261027054440_knowly_extraction_quality.sql` | Поддержка цитат, спанов извлечения и сессий обработки | Применена |
| 07 | `20261027105941_knowly_task_action_undo.sql` | Квитанции действий с задачами и атомарный откат (undo) | Применена |
| 08 | `20261027150401_knowly_study_sessions.sql` | Учебные сессии и прогресс по шагам | Применена |
| 09 | `20261027182331_knowly_worker_health.sql` | Мониторинг здоровья и контрольные метки worker | Применена |
| 10 | `20261027185500_knowly_fair_output.sql` | Справедливая диспетчеризация очередей по аккаунтам | Применена |
| 11 | `20261029110502_calendar_sources.sql` | Источники календаря (ICS/Webcal) и внешние события | Применена |
| 12 | `20261029113204_learning_review.sql` | Учебные предметы, темы, карточки и повторения | Применена |
| 13 | `20261029114716_learning_reminders.sql` | Расписание и сканирование напоминаний карточек | Применена |
| 14 | `20261030142237_knowly_study_pack_versions.sql` | Версионирование учебных пакетов и попыток | **Отложена (Не применена)** |
| 15 | `20261103172826_calendar_change_outbox.sql` | Исходящая очередь уведомлений об изменениях календаря | **Отложена (Не применена)** |
| 16 | `20261104041639_calendar_microsoft_oauth.sql` | Серверные OAuth-сессии Microsoft Graph | **Отложена (Не применена)** |
| 17 | `20261104151933_erasure_access_guard.sql` | Защита от чтения при удалении аккаунта (RLS guard) | **Отложена (Не применена)** |
| 18 | `20261106172415_learning_linked_cards.sql` | Связанные карточки со ссылками на первоисточники | **Отложена (Не применена)** |
| 19 | `20261106174757_learning_reminder_scan.sql` | Курсоры фонового обхода очереди напоминаний | **Отложена (Не применена)** |
| 20 | `20261108083334_telegram_business_access.sql` | Защищённая привязка и правила Telegram Business | **Отложена (Не применена)** |

---

## 2. Детальный аудит 7 неприменённых миграций

Все 7 неприменённых миграций спроектированы по принципу **Additive-First**:
- Не содержат деструктивных операций (`DROP TABLE`, `DROP COLUMN`, переименований).
- Содержат оператор `CREATE TABLE IF NOT EXISTS` и идемпотентные проверки политик.
- Каждая таблица защищена принудительным `ENABLE ROW LEVEL SECURITY`.
- Доступ для ролей `anon` и `authenticated` полностью запрещён ограничивающими политиками (`AS RESTRICTIVE ... USING (false) WITH CHECK (false)`), доступ разрешён исключительно через серверный `service_role`.

### 2.1. `20261030142237_knowly_study_pack_versions.sql`
- **Таблицы:**
  - `study_pack_versions`: неизменяемые архивные копии учебных пакетов при повторной генерации;
  - `study_pack_attempts`: история ответов пользователя на конкретные версии вопросов;
  - `study_pack_regenerations`: журнал связей старых и новых версий пакетов.
- **Безопасность:** Backend-only RLS, каскадное удаление по `(user_id, task_id)`.

### 2.2. `20261103172826_calendar_change_outbox.sql`
- **Таблицы:**
  - `calendar_change_outbox`: агрегированные счетчики изменений (добавлено/изменено/удалено) без пользовательского контента.
- **Индексы:** `calendar_change_outbox_due` по `(next_attempt, user_id, source_id)`.

### 2.3. `20261104041639_calendar_microsoft_oauth.sql`
- **Таблицы:**
  - `calendar_oauth_sessions`: временные серверные состояния авторизации OAuth с зашифрованными учетными данными.
- **Индексы:** по `expires_at` для быстрой очистки просроченных сессий и `(user_id, source_id)`.

### 2.4. `20261104151933_erasure_access_guard.sql`
- **Схема:** создаёт изолированную служебную схему `knowly_private`.
- **Функция:** `knowly_private.account_active()` — `SECURITY DEFINER` с фиксированным `SET search_path = pg_catalog`, проверяет отсутствие активного запроса на удаление в `account_erasure`.
- **Политики:** навешивает ограничивающую политику `knowly_erasure_read_guard` на 18 публичных таблиц (`messages`, `tasks`, `documents`, `chunks`, `plans` и др.) и `knowly_erasure_storage_guard` на бакет `storage.objects ('knowly-private')`.
- **Эффект:** предотвращает доступ к данным даже при наличии у клиента действующего JWT, если аккаунт помечен на удаление.

### 2.5. `20261106172415_learning_linked_cards.sql`
- **Таблицы:**
  - `learning_linked_cards`: хранит только идентификаторы `(task_id, resource_id, question_hash)` без текста вопроса/ответа.
- **Целостность:** `UNIQUE(user_id, task_id, resource_id, question_hash)`, каскадное удаление к `learning_cards`.

### 2.6. `20261106174757_learning_reminder_scan.sql`
- **Таблицы:**
  - `learning_reminder_scans`: сохраняет позицию курсора фонового worker (`scan_until`, `after_due`, `after_id`), исключая повторные полные сканы БД.

### 2.7. `20261108083334_telegram_business_access.sql`
- **Таблицы:**
  - `telegram_business_bindings`: привязка Telegram Business с зашифрованными учетными данными (`connection_cipher`) и правилами фильтрации (`rules_cipher`).
- **Безопасность:** хранит хеш секрета источника (`source_secret_hash`), номер версии и флаг отзыва (`revoked`).

---

## 3. Пошаговый протокол применения миграций

```mermaid
flowchart TD
    A["1. Создание бэкапа Supabase"] --> B["2. Верификация бэкапа (размер > 0, валидный SQL/pg_dump)"]
    B --> C["3. Тестовый прогон на disposable PostgreSQL"]
    C --> D["4. Запуск python -m app.migrate на целевой БД"]
    D --> E["5. Проверка deploy/preflight.py --database"]
    E --> F["6. Проверка check_server_schema()"]
```

### Шаг 1: Создание резервной копии Supabase
1. **Через Supabase Dashboard:**
   - Открыть проект в консоли Supabase: `Settings -> Database -> Backups`.
   - Инициировать ручной снимок (Snapshot / Point-in-time backup).
2. **Через CLI или утилиту `pg_dump`:**
   ```bash
   pg_dump "postgresql://postgres:[PASSWORD]@[HOST]:5432/postgres?sslmode=verify-full&sslrootcert=prod-ca.crt" \
     --format=custom \
     --file=knowly_backup_$(date +%Y%m%d_%H%M%S).dump
   ```
3. **Проверка бэкапа:**
   - Убедиться, что файл бэкапа не пуст (`> 0 байт`).
   - Проверить читаемость через `pg_restore --list <файл.dump>`.

### Шаг 2: Тестовый прогон на одноразовой базе данных (Disposable DB)
Перед накатом на рабочую БД запустить тестовую верификацию:
```bash
$env:KNOWLY_TEST_DISPOSABLE="1"
$env:KNOWLY_TEST_POSTGRES="postgresql://postgres:pass@127.0.0.1:5432/knowly_test"
python -m unittest tests.test_postgres
```

### Шаг 3: Накат миграций на рабочую БД
Запустить мигратор проекта:
```bash
$env:DATABASE_URL="postgresql://[USER]:[PASS]@[HOST]:5432/postgres?sslmode=verify-full"
python -m app.migrate
```
Мигратор [`app/migrate.py`](file:///c:/Users/ilska/Downloads/knowly/app/migrate.py):
1. Захватывает транзакционный advisory lock: `SELECT pg_advisory_xact_lock(610230001)`.
2. Проверяет таблицу `public.knowly_migrations`.
3. Последовательно исполняет отсутствующие `.sql` файлы.
4. Фиксирует применённые миграции в `knowly_migrations`.

> [!NOTE]
> Если миграции применяются через Supabase SQL Editor вручную, необходимо обязательно добавить записи в таблицу `knowly_migrations`, иначе проверка `check_server_schema()` заблокирует запуск API:
> ```sql
> INSERT INTO public.knowly_migrations (name) VALUES
>   ('20261030142237_knowly_study_pack_versions.sql'),
>   ('20261103172826_calendar_change_outbox.sql'),
>   ('20261104041639_calendar_microsoft_oauth.sql'),
>   ('20261104151933_erasure_access_guard.sql'),
>   ('20261106172415_learning_linked_cards.sql'),
>   ('20261106174757_learning_reminder_scan.sql'),
>   ('20261108083334_telegram_business_access.sql')
> ON CONFLICT DO NOTHING;
> ```

### Шаг 4: Пост-проверка готовности (Verification)
Запустить утилиту предполётной проверки:
```bash
python deploy/preflight.py --database
```
Критерии успеха:
1. `All project migrations are present in public.knowly_migrations`.
2. `check_erasure_schema` проходит успешно для всех 83 таблиц удаления.
3. `Database has no public tables without RLS`.
4. Бакет `knowly-private` настроен как приватный с лимитом 10 МиБ.
5. `Read-only database readiness checks passed`.

---

## 4. План отката и аварийного восстановления (Rollback Strategy)

Поскольку все 7 миграций являются строго аддитивными:
1. **При сбое во время применения:** транзакционный блок PostgreSQL откатывает неудавшуюся миграцию, сохраняя целостность БД.
2. **В случае необходимости отката:**
   - Таблицы `study_pack_versions`, `calendar_change_outbox`, `calendar_oauth_sessions`, `learning_linked_cards`, `learning_reminder_scans`, `telegram_business_bindings` не затрагивают существующие таблицы и могут быть изолированы.
   - Политика `knowly_erasure_read_guard` и схема `knowly_private` при необходимости отключаются командой:
     ```sql
     DROP POLICY IF EXISTS knowly_erasure_read_guard ON public.messages; -- и аналогично для остальных таблиц
     DROP SCHEMA IF EXISTS knowly_private CASCADE;
     ```
   - При критическом сбое восстановить БД из созданного на Шаге 1 дампа через `pg_restore --clean --if-exists`.
