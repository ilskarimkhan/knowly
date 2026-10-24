# Hosted Supabase: Knowly

Организация `knowly`, проект [`knowly`](https://supabase.com/dashboard/project/komgscpsbbdceldjuvgh).
Project ref: `komgscpsbbdceldjuvgh`; API: `https://komgscpsbbdceldjuvgh.supabase.co`.
Регион: `ap-northeast-2` (Сеул). Это существующий проект пользователя; новый платный ресурс не создавался.

## Что применено через MCP

1. `knowly_core`: таблицы API/worker, планера, документов, учебных наборов, коннекторов и pgvector.
2. `knowly_offline_sync`: runtime policies, AI grants, document permissions, локальные vectors и протокол синхронизации.
3. `knowly_supabase_hardening`: pgvector в `extensions`, RLS init plans, явный запрет browser roles для служебных таблиц, default privilege hardening, tenant FK/indexes и MIME/size policy приватного bucket.

Всего 36 public tables с RLS: 18 допускают только SELECT своих строк через authenticated, 18 закрыты от anon/authenticated и обслуживаются API/worker. Все клиентские записи идут через Knowly API; service role/DB DSN не предназначены для frontend/desktop.

Private bucket `knowly-private`: `public=false`, 10 MiB, PDF/TXT/PNG/JPEG/DOCX/PPTX/XLSX. Storage read policy ограничивает путь первым сегментом UUID пользователя. Реальных файлов не загружали.

Проверка [verify.sql](verify.sql) прошла на managed проекте: два синтетических UUID видят только свои строки; anon, прямые browser writes, чтение 18 служебных таблиц и связь сообщения с задачей другого владельца отвергаются. Проверены storage path predicate и pgvector distance. Все синтетические записи откатились. После проверки application tables пусты.

Security Advisor: 0 findings. Performance Advisor: нет WARN/ERROR, есть INFO о ещё не использованных индексах новой базы. Индексы для FK/очередей/tenant queries сохранены; удалять их из-за отсутствия production workload сейчас не следует. [Объяснение unused_index](https://supabase.com/docs/guides/database/database-linter?lint=0005_unused_index).

## История миграций

[deployment.json](deployment.json) хранит project ref, remote migration versions, соответствующие source files и SHA-256 файлов. MCP назначает свои timestamp versions; старые source filenames сохраняются для совместимости с существующим Python runner.

`public.knowly_migrations` также заполнен всеми тремя source filenames. Поэтому `python -m app.migrate` не должен повторно применять уже установленную схему. Не запускайте `supabase db push`/`migration repair` вслепую: сначала сопоставьте CLI history и manifest. Следующие SQL-файлы создавайте через `supabase migration new`, проверяйте на disposable БД, применяйте MCP и одновременно обновляйте application ledger. Пароли, API keys и DSN в manifest не входят.

## Подключение API

В рабочем пространстве создан игнорируемый Git файл `.env.supabase` с URL и активным современным publishable key. Он не содержит DB password, service role key или Fernet key. Публикабельный ключ не является заменой серверным credentials.

Для запуска **тестового** сервера нужно безопасно добавить:

- `DATABASE_URL`: server-only connection/pooler DSN из Connect, с TLS. Не отправляйте пароль в чат и не коммитьте его. Migration/admin DSN и production runtime identity должны разделяться; ограничение реального runtime DSN и сквозной tenant context из security review всё ещё требуют отдельной работы.
- `SUPABASE_SECRET_KEY` (legacy fallback: `SUPABASE_SERVICE_ROLE_KEY`): только серверу, для private Storage.
- `KNOWLY_ENCRYPTION_KEY`: постоянный Fernet key для source credentials; хранить отдельно от БД.

После заполнения секретов:

```sh
python -m dotenv -f .env.supabase run -- uvicorn app.main:app --host 127.0.0.1 --port 8000
python -m dotenv -f .env.supabase run -- python -m app.worker
```

Profile задаёт `server/cloud`, Supabase Auth/Storage. При Supabase Auth и отсутствии DATABASE_URL backend теперь отказывается от случайного SQLite fallback. Поддерживается `SUPABASE_PUBLISHABLE_KEY`, с совместимым fallback на legacy `SUPABASE_ANON_KEY`.

Desktop по-прежнему использует device profile и локальную базу, а sync обращается к **Knowly API**, не напрямую к Postgres. Supabase login/refresh интерфейс находится в отдельном frontend.

Размещение реальных данных школьников, региональный контур, договоры/возраст, lifecycle удаления и оставшиеся backend риски необходимо проверить до production. Наличие схемы и нулевого списка DB advisories не является сертификатом безопасности приложения. См. [правовой review](../docs/reviews/LEGAL-2026-10-23.md) и [оставшиеся ограничения](../docs/reviews/FOLLOWUP-0.3.md).
