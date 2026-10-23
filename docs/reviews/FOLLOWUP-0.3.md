# Что изменено после review в 0.3

Это инженерный follow-up к [аудиту adbb93b](SECURITY-2026-10-23.md), не повторный полный pentest и не юридическое заключение о готовности релиза.

| Исходная находка | Изменение | Остаточная граница |
|---|---|---|
| S01, зависимости | pypdf 6.21.2 / PyJWT 2.15.0; новая инвентаризация включает desktop/encryption extras | Проверка опубликованных metadata не исключает неизвестные уязвимости и не заменяет native SBOM |
| S02, parser environment | Очищенный env, копируется только код, отдельный temp/cwd, ограниченная конкуренция, optional required bubblewrap | Default limits не полноценная OS-песочница; native Windows limits/изоляция требуют работы; bubblewrap в этой среде не проверен |
| S03, AI revocation | Новые attachments получают source/channel policy; retrieval/index проверяют source и document ai_allowed | Полный lineage уже созданных resources/tasks/conversations ещё не построен; для старого импорта нужен backfill |
| S04, link-code | Изменение source invalidates старые коды привязки | Полный lifecycle disconnect/renew/delete всё ещё требует доработки |
| S06, внешняя AI обработка | Local default; отдельные expiring cloud grants по provider/purpose; minor/unknown заблокированы, Gemini выключен по умолчанию; локальный OCR | Regex остаётся неполным, adult — self-declaration, guardian/school flows и договорные основания не реализованы |
| S07, originals | Компенсирующее удаление при DB failure/отзыве в upload/attachment path | Нет общей object reconciliation/retention, ошибки cleanup и backup требуют отдельного процесса |
| S08, удаление | Document/task deletion, cleanup jobs, sync tombstones; disabled subscriptions больше не планируются watcher-ом | Не реализовано полное стирание аккаунта, receipts/history/backup и всех производных объектов |
| S11, auth mode | Неизвестное значение отвергается; desktop использует loopback, OS vault, отдельные profiles | Local token expiry/rotation/revocation и cloud incident policy всё ещё нужны |

S05 (общие квоты/ingress), S09 (наименьшие полномочия реального server DSN), S10 (JWKS cooldown), S12 (полный security audit) не закрыты этой работой. Есть per-process ограничение parser/inference concurrency, но оно не заменяет глобальные квоты и сетевую защиту.

Новые особенности требуют отдельного threat model: доверенный локальный inference runtime, OS credential store, desktop bridge и подписанные обновления, account binding, конфликтные копии и история синхронизации. Не распространять server service key/DSN в desktop. SQLite по умолчанию plaintext с правами файла; полное шифрование БД — только в явно включённом SQLCipher mode. Оригиналы desktop шифруются отдельно.

Правовые ограничения исходного review сохраняются. Gemini adult flag не делает школьный продукт допустимым по условиям платформы. Локальная обработка не отменяет авторские права, правила источников и обязанности при последующем sync.

Новая [инвентаризация зависимостей](dependencies-0.3.json) относится к 0.3; исходный snapshot 23.10.2026 для adbb93b сохранён без изменения. Пакеты/версии, лицензии и hashes перечислены отдельно; новые SQLCipher/desktop/native dependencies требуют проверки перед распространением сборки. Права на название Knowly и лицензию собственного приложения этим коммитом не определяются.
