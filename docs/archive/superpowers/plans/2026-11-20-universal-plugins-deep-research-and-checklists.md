# План реализации: Универсальная экосистема плагинов/MCP, глубокий Perplexity-style ресерч в PDF и генерация чек-листов задач

## 1. Контекст и цели
Пользователь поставил задачу:
1. **Качество создания документов, списков, инфографики, ответа агента и ресерча**:
   - Автоматический экспорт глубокого ресерча в издательский PDF (`NumberedCanvas`, титул, кликабельные сноски, матрица преимуществ/ограничений).
   - Генерация структурированных чек-листов и списков дел в Excel (`.xlsx`) с бейджами статусов, приоритетов и формулами прогресса.
2. **Возможность подключать всё что угодно как плагины или MCP без ограничений**:
   - Поддержка произвольных вебхуков на лету (`CustomWebhookPlugin`, `/add_webhook`).
   - Интерактивная панель управления плагинами (`/plugins`, `/mcp`, кнопки навигации по плагинам).
   - Естественно-языковое распознавание запросов к плагинам (Teams, Unity, Notion, GitHub, YouTube, Google Docs, Instagram, Устройства/IoT, API).

---

## 2. Архитектура и изменения по модулям

### Модуль 1: `app/universal_plugins.py`
- Добавление `CustomWebhookPlugin`:
  - Динамическая регистрация внешних вебхуков (Make, Zapier, n8n, Slack, Discord, внутренние API).
  - Инструменты: `custom_webhook_call` с передачей произвольного JSON payload.
- Функция `format_plugins_dashboard(registry)`:
  - Форматирует структурированный отчёт по всем активным плагинам и инструментам.
- Метод `get_plugin_details(plugin_name)`:
  - Возвращает подробное описание и список сигнатур инструментов выбранного плагина.

### Модуль 2: `app/reflex_gate.py`
- Добавление `IntentType.PLUGIN_INFO`:
  - Распознавание запросов вида: «какие плагины есть?», «список плагинов», «покажи mcp», «что умеешь подключать?».
- Распознавание запросов на чек-листы в Excel:
  - «составь чек-лист ... в excel», «список дел на неделю в xlsx» -> `IntentType.STUDY_ARTIFACT` с `format="xlsx"`, `table_type="checklist"`.
- Распознавание глубокого ресерча с экспортом в документ:
  - «исследование ... в pdf», «ресерч ... в pdf» -> `IntentType.RESEARCH` с `export_format="pdf"`.

### Модуль 3: `app/agentic_engine.py` и `app/brain_orchestrator.py`
- В `ResearchTopicTool`:
  - Если в запросе присутствует указание на PDF или документ, автоматически формируется `file_bytes=report.export_pdf()` и имя файла `Issledovanie_{topic}.pdf`.
  - В Telegram возвращается как Perplexity-style выжимка, так и прикреплённый документ.
- В `GenerateStudyArtifactTool`:
  - При `fmt in ("xlsx", "checklist", "excel")` вызов `generate_checklist_workbook` или `generate_spreadsheet` с сохранением артефакта.
- В `app/brain_orchestrator.py`:
  - Обработка `IntentType.PLUGIN_INFO` с интерактивной клавиатурой.
  - Передача `file_bytes` и `filename` при исследованиях и чек-листах.

### Модуль 4: `run_telegram_bot.py`
- Обработка команд `/plugins` и `/mcp`.
- Обработка команды `/add_webhook <name> <url> [method]`.
- Обработка callback-запросов `plugin:<name>`: вывод карточки инструментов плагина с кнопкой прямого тестового вызова.
- Корректная отправка сгенерированных PDF-исследований и XLSX-чеклистов.

---

## 3. План тестирования и приемки
1. `tests/test_universal_plugins_and_research.py`:
   - Тест динамической регистрации кастомных вебхуков и вызова инструмента.
   - Тест `format_plugins_dashboard` и карточки плагина.
   - Тест распознавания `IntentType.PLUGIN_INFO`, чек-листов и ресерча с PDF.
   - Тест экспорта ресерча в PDF через `ResearchTopicTool`.
2. Регрессионные тесты:
   - `tests/test_reflex_gate.py`
   - `tests/test_brain_orchestrator.py`
   - `tests/test_prompt_adaptive_presentations_and_flux.py`
   - `tests/test_study_pack_and_generic_api.py`
3. Прогон `ruff check` и `ruff format`.
