# Отчёт о готовности к общей приёмке и развёртыванию (Deployment & Verification Readiness)

**Проект:** Knowly  
**Ветка:** `feat/retrieval-coverage` (PR №2)  
**Дата аудита:** 08.11.2026  
**Статус готовности:** Backend-каркас полностью стабилизирован и протестирован. Подготовлен к общей приёмке и развёртыванию на VPS.

---

## 1. Сводный статус подсистем

| Подсистема | Реализовано в коде | Статус тестирования | Ограничения и внешние зависимости |
|---|---|---|---|
| **Ядро API и Worker** | Очереди задач, справедливое планирование, 3 изолированные полосы (`delivery`, `service`, `compute`), аренда задач (`leases`), heartbeat, graceful shutdown | 1233 теста в [`tests/`](file:///c:/Users/ilska/Downloads/knowly/tests/) пройдены (100% OK, 0 ошибок на Windows) | Supabase остаётся основной серверной БД; SQLite/SQLCipher для локального режима |
| **Качество извлечения и парсеры (F08/F09)** | DOCX (текст, таблицы, сноски `docx_notes`), PPTX (слайды, таблицы, заметки `pptx_notes`), PDF, XLSX, изображения (Tesseract OCR), защита от Zip Slip / OOXML traversal | Покрыто тестами [`tests/test_stage2_parsers.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_stage2_parsers.py), [`tests/test_agent_security_regressions.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_agent_security_regressions.py) | Реальный вызов модели ограничен квотой; парсер запускается в отдельном непривилегированном контейнере |
| **Календарь и расписание** | Парсинг ICS, расчёт окон доступности, учёт quiet hours, дельта-опрос Microsoft Graph, OAuth-обмен токенов | Проверено в [`tests/test_calendar.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_calendar.py), [`tests/test_calendar_window.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_calendar_window.py), [`tests/test_calendar_oauth.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_calendar_oauth.py) | Microsoft Graph требует регистрации приложения в Azure Entra ID с разрешениями на календарь |
| **Telegram Bot API & Mini App** | Привязка через link code, обработка команд, подтверждение предложений кнопками в чате, Mini App экраны задач, карточек и настроек | Проверено в [`tests/test_telegram_ui.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_telegram_ui.py), [`tests/test_miniapp.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_miniapp.py) и браузерных тестах | Личные чаты бота разделены с бизнес-чатами; проверка на реальном телефоне отложена до приёмки |
| **Telegram Business** | Безопасный приём событий, проверка владельца, зашифрованное хранилище правил чатов, фильтрация по include/exclude, отзыв доступа | Проверено в [`tests/test_telegram_business_ingest.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_telegram_business_ingest.py), [`tests/test_telegram_business_binding.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_telegram_business_binding.py) | Требует Telegram Business аккаунт и флаг `KNOWLY_TELEGRAM_BUSINESS_PREVIEW=1`; чтение реальных чатов не включено |
| **Десктоп и локальный режим** | Автономный HTTP-сервер, локальный планировщик, шифрование SQLite/SQLCipher, автономный viewer | Проверено в [`tools/desktop_smoke.py`](file:///c:/Users/ilska/Downloads/knowly/tools/desktop_smoke.py) (код 0) | Запуск локальный, данные изолированы на устройстве пользователя |
| **Безопасность и удаление данных** | Сквозной provenance (origins), 83 таблицы удаления в `check_erasure_schema`, RLS-политики на всех таблицах, шифрование Fernet | Проверено в [`tests/test_schema_erasure_guard.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_schema_erasure_guard.py), [`tests/test_agent_security_regressions.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_agent_security_regressions.py) | Неприменённые миграции должны быть накатаны после бэкапа Supabase |

---

## 2. Проверка соответствия контрольным точкам (Quality Gates)

На основании плана развития [`docs/reviews/DEVELOPMENT-PLAN-2026-10-26.md`](file:///c:/Users/ilska/Downloads/knowly/docs/reviews/DEVELOPMENT-PLAN-2026-10-26.md):

### Gate A (Приватность и целостность) — **ВЫПОЛНЕН**
- [x] Все цепочки происхождения данных (provenance) отслеживаются сквозным образом (`artifact_origins`, `origin_authorizations`, `origin_tombstones`).
- [x] Отзыв доступа к документу/источнику немедленно отменяет запланированные задания и блокирует обращение к ИИ.
- [x] Порядок событий в очередях и монотонность версий гарантируются транзакционными блокировками и проверками версий.
- [x] Исключены утечки дескрипторов и гонки блокировок файлов на Windows и POSIX.

### Gate B (Кандидаты, покрытие парсеров и точность) — **ВЫПОЛНЕН В ТЕСТОВОМ КОНТУРЕ**
- [x] Полноценная поддержка извлечения из сложных форматов (DOCX со сносками, PPTX с таблицами и заметками докладчика, OCR для изображений).
- [x] Явные индикаторы неполноты (`partial`, `needs_ocr`, `omitted_ranges`), предотвращающие «тихие пропуски».
- [x] Защита от prompt injection и вредоносных путей архивов (Zip Slip / OOXML traversal).
- [x] Лексический fallback при исчерпании квот эмбеддингов.

### Gate C (Пользовательский цикл пилота) — **ПОДГОТОВЛЕН К ПРИЁМКЕ**
- [x] Полный сквозной цикл в коде: загрузка материала → генерация кандидатов → инспекция цитат → подтверждение кнопками Telegram / Mini App → фиксация в плане → учебные карточки.
- [x] Onboarding собственного бота через BotFather описан в [`docs/SETUP.md`](file:///c:/Users/ilska/Downloads/knowly/docs/SETUP.md).
- [ ] Оценка конверсии реальных пользователей (Gate C: 8 из 10) запланирована на этап закрытого пилота.

### Gate D (Эксплуатационная надёжность) — **ПОДГОТОВЛЕН К РАЗВЁРТЫВАНИЮ**
- [x] Контейнеры развёртывания [`deploy/compose.yaml`](file:///c:/Users/ilska/Downloads/knowly/deploy/compose.yaml) снабжены лимитами ресурсов (`cpus: 1.0`, `mem_limit: 768m`, `read_only: true`, `cap_drop: [ALL]`).
- [x] Внутренний сервис парсинга изолирован в отдельной сети `parser_net` без выхода в Интернет.
- [x] Обратный прокси Caddy настроен на блокировку внутренней документации/Swagger и защиту от перегрузок по тайм-аутам и телу запросов.
- [x] Предполётная проверка [`deploy/preflight.py`](file:///c:/Users/ilska/Downloads/knowly/deploy/preflight.py) покрыта автоматическими тестами [`tests/test_deploy_preflight.py`](file:///c:/Users/ilska/Downloads/knowly/tests/test_deploy_preflight.py).

---

## 3. Требования к инфраструктуре развёртывания

### Рекомендуемый VPS
- **Провайдер/Тариф:** Hoster.kz Cloud 1-2-25 (или аналогичный: Hetzner, DigitalOcean).
- **Характеристики:** 1 vCPU, 2 GB RAM, 25 GB NVMe, Ubuntu 24.04 LTS.
- **Ориентировочная стоимость:** ~3 800 ₸/мес (~$8,5).
- **Сетевые порты:**
  - `22/tcp` (SSH) — доступ только по ключам для администратора;
  - `80/tcp`, `443/tcp` (HTTP/HTTPS) — доступ для входящего трафика Caddy;
  - Порты `8000` (API), `8001` (Parser) и `5432` (Postgres) наружу **не открываются**.

### Домен и сертификаты
- **Домен:** бесплатный DuckDNS (например, `<subdomain>.duckdns.org`) либо собственный домен.
- **TLS:** автоматический выпуск и продление Let's Encrypt через Caddy (порты 80/443).

### Внешние сервисы
1. **Supabase (Сеул / Cloud):**
   - Проект активен, URL и anon-ключ настроены;
   - Перед первым запуском боевого сервера применить 7 отложенных миграций по [`docs/MIGRATIONS_PLAYBOOK.md`](file:///c:/Users/ilska/Downloads/knowly/docs/MIGRATIONS_PLAYBOOK.md).
2. **Groq Cloud:**
   - Модель по умолчанию: `openai/gpt-oss-20b` (или `llama-3.3-70b-versatile`);
   - Установлен суточный лимит: `KNOWLY_AI_DAILY_CALLS=20` на пользователя.
3. **Telegram Bot:**
   - Токен, полученный у `@BotFather`;
   - Webhook настраивается на `https://<DOMAIN>/api/hooks/telegram/<SOURCE_ID>`.

---

## 4. Чек-лист перед запуском пилота

```markdown
- [ ] 1. Создать и верифицировать резервную копию Supabase (Шаг 1 MIGRATIONS_PLAYBOOK.md)
- [ ] 2. Применить 7 аддитивных миграций через python -m app.migrate или Supabase SQL Editor
- [ ] 3. Проверить готовность БД: python deploy/preflight.py --database
- [ ] 4. Арендовать VPS и настроить DNS-запись домена на публичный IPv4
- [ ] 5. Создать deploy/.env на сервере на базе deploy/.env.example с секретами
- [ ] 6. Собрать и запустить Docker Compose:
       docker compose --env-file deploy/.env -f deploy/compose.yaml build api
       docker compose --env-file deploy/.env -f deploy/compose.yaml up -d
- [ ] 7. Проверить статус контейнеров: docker compose -f deploy/compose.yaml ps
- [ ] 8. Подключить тестового Telegram-бота и провести live-проверку первого документа
```
