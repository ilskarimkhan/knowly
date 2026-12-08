# Карта архитектуры Knowly

Единый технический ориентир по актуальным модулям backend и точкам расширения для следующих этапов (Conversational Brain и Personal QR Bridges).

---

## 1. Актуальные контуры системы

### 1.1. Когнитивное ядро (Cognitive Core)
- `app/brain_orchestrator.py` — единый фасад обработки пользовательских запросов (`process_user_request`, `orchestrate_telegram_turn`) и Human-in-the-Loop подтверждения/отклонения предложений (`apply_staged_proposal`, `reject_staged_proposal`, `handle_proposal_callback`), интегрированный с `WorkingMemory` и `aparse_intent_with_nlu`.
- `app/nlu_router.py` — гибридный структурированный NLU-маршрутизатор (`IntentParseResult`, `aparse_intent_with_nlu`, `parse_intent_deterministic`, `parse_natural_deadline`, `detect_user_language`) для многоходового контекста на RU/KK/EN: в онлайне обращается к `FreeAIRouter().chat_structured(..., role="fast_nlu")` при низкой уверенности, в офлайне/fallback использует детерминированный разбор.
- `app/reflex_gate.py` — быстрая детерминированная классификация намерений (`classify_intent_fast`, `extract_deterministic_intent`, `IntentType`, `StructuredIntent`), отсеивающая простые команды и диалоговые реплики без лишних LLM-вызовов.
- `app/agentic_engine.py` — реестр инструментов и многошагового выполнения (`AgentTool`, `ManageTasksTool`, `FsrsReviewTool`, `GenerateStudyArtifactTool`, `WebWatchTargetTool`, `consume_staged_proposal` и др.).
- `app/session_context.py` — диалоговое состояние пользователя (`UserSessionContext`, `WorkingMemory`, `resolve_context_references`, `format_working_memory_block`, `UserMemoryProfile`, `SocraticState`, `UploadedFileRef`, `recent_turns`, `pending_clarification`, `last_artifact_id`) с сериализацией в БД (`user_session_contexts`).
- `app/ai_router.py` — маршрутизация провайдеров (`FreeAIRouter`, `get_ai_router`), единые cooldown-окна, Vision (`vision_json`), STT (`speech_to_text`), TTS (`text_to_speech`) и структурированные JSON-ответы с автовосстановлением.

### 1.2. Контур чатов и приватности (Chats, Provenance & Privacy)
- `app/chat_access_control.py` — гранулярный контроль доступа к внешним чатам (`off` по умолчанию / `read_only` / `draft_approve` / `auto_reply`), регистрация чатов (`register_discovered_chat`), кросс-чатовая склейка дублей в `brain_proposals` и `tasks` через `artifact_origins`, изолированный загрузчик контекста (`get_isolated_chat_context`), управляемая публичная база заметок (`add_chat_public_note`, `list_chat_public_notes`, `delete_chat_public_note`) и жизненный цикл черновиков (`approve_reply_draft`, `reject_reply_draft`).
- `app/chat_extraction.py` — детерминированный многоязычный (RU/KK/EN) экстрактор учебных кандидатов задач и дедлайнов с защитой от чат-шума и сохранением неопределённости (`extract_candidates`, `ExtractionResult`, `ExtractedCandidate`).
- `app/chat_attachments.py` — мультимодальный контур вложений чата (`aprocess_incoming_chat_attachment`, `extract_document_text`, `check_chat_attachment_permission`): fail-closed проверка режима **до** скачивания байтов или вызова Vision/STT/парсеров; при `off` вложения отбрасываются до загрузки.
- `app/chat_reply_agent.py` — строго изолированный генератор черновиков и автоответов (`generate_isolated_reply`, `agenerate_isolated_reply`, `build_isolated_reply_prompt`, `detect_prompt_injection`) с гарантией **Zero Cross-Origin Leakage** (контекст строго одного чата `C` + явно разрешённые `chat_public_notes` при `allow_public_notes=1`).
- `app/provenance.py` — сквозная модель происхождения (`add_origins`, `origins_for`, `origin_allowed`, `allowed`, `require`, `retire_origin`, `Reader`), таблица `artifact_origins` и блокирующие отметки отзыва `origin_tombstones`.
- `app/privacy.py` — проверка активности аккаунта и каскадное удаление всех пользовательских данных (`active`, `request_erasure`, `erase_account`).

### 1.3. Учебный контур и артефакты (Learning & Artifacts)
- `app/tasks.py` — просмотр и ручная коррекция задач (`view`, `correct`, `TaskCorrection`).
- `app/planner.py` — детерминированный расчёт учебного плана (`make_plan`, `plan_period`, `plan_horizon`, `load_schedule`, `available_intervals`).
- `app/fsrs.py` — интервальное повторение карточек по алгоритму FSRS (`FSRSItem`, `step`, `retrievability`, `interval_for_retention`).
- `app/socratic_tutor.py` — пошаговый Сократовский разбор задач и проверка шагов ученика (`analyze_problem`, `analyze_problem_with_llm`, `evaluate_socratic_reply_with_llm`).
- `app/study_station.py` — интерактивная проверка понимания и повторение по версионированным учебным наборам (`load`, `review_question_ids`, `submit`).
- Генераторы материалов и артефактов:
  - Учебники, документы, таблицы, схемы и презентации: `app/handbook_pipeline.py`, `app/handbook_renderer.py`, `app/documents.py`, `app/infographics.py`, `app/pptx_generator.py` / `app/xlsx_export.py`.
  - Актуальный видео-контур (`Remotion` + QA + Vision): `app/video_agent/pipeline.py` (`render_product_launch_video`, `patch_rendered_video_scene`) и вспомогательные модули внутри `app/video_agent/`.
  - **Legacy-совместимость:** `app/video_orchestrator.py` (вместе с `app/video_ai_provider.py`, `app/video_audio_assets.py`, `app/video_scene_renderer.py`) сохранён только для обратной совместимости вызовов из `app/agentic_engine.py` (`generate_video_artifact`), `app/artifact_editor.py` и регрессионных тестов `tests/test_phase2_video_pipeline.py`, `tests/test_phase3_video_integration.py`. Новые видео-функции строятся в `app/video_agent/`.

### 1.4. Эксплуатация, очереди и БД (Ops, Reliability & DB)
- `app/migrate.py` — канонический раннер и валидатор паритета SQL-миграций из `supabase/migrations/` (`validate_migration_files`, `apply_migrations`, `--check`, `--dry-run`).
- `app/schema_guard.py` — fail-closed проверка наличия всех пользовательских таблиц из `ERASURE_TABLES` и схемы удаления (`check_erasure_schema`, `check_server_schema`).
- `app/db_pool.py` — ограниченный пул PostgreSQL (`pool_size` строго `1..8`), таймауты и диагностический снимок без PII/DSN (`pool_snapshot`).
- `app/queueing.py` — разделение очередей на классы и линии (`fast` vs `compute` vs `service`), лимиты глубины с backpressure (`QueueFullError`, `429 QUEUE_FULL`) и агрегат `queue_depth_snapshot`.
- `app/worker.py` и `app/worker_health.py` — раздельные воркеры по линиям (`fast`, `compute`, `service`), lease fencing и публикация heartbeat.
- `app/ops_alerts.py` и `app/readiness.py` — диагностика `/ready`, алерты деградации БД, очередей, worker и провайдеров без PII (`evaluate_alerts`).
- `app/pilot_telemetry.py` — агрегированная воронка пилота без PII в таблице `pilot_funnel_counters` (`record_funnel_event`, `pilot_funnel_snapshot`), экспортируемая в `/api/runtime/diagnostics` и `/api/runtime/operations`.
- `tools/backup_restore_drill.py` — воспроизводимый backup/restore тест с SHA-256 проверкой и контролем `ERASURE_TABLES` / `provenance`.

---

## 2. Точки расширения для следующих 2 этапов

### 2.1. Этап 1 (завершён): Conversational Brain (`Working Memory` + структурированный `LLM-NLU`)
- **Working Memory и coreference (`app/session_context.py`):** в `UserSessionContext` добавлен структурированный объект `WorkingMemory` (`active_task_id`, `active_task_title`, `active_proposal_id`, `active_chat_id`, `active_chat_title`, `active_draft_id`, `active_subject`, `current_goal`, кольцевой буфер `recent_entities` до 5 элементов, `pending_clarification`), XML-блок `<working_memory>` (`format_working_memory_block`) и резолвер местоимений/отсылок `resolve_context_references` для RU/KK/EN с автоматической очисткой через `clear_conversation_context` и `erase_account`.
- **Гибридный NLU и оркестрация (`app/nlu_router.py`, `app/brain_orchestrator.py`, `app/agentic_engine.py`, `run_telegram_bot.py`):** реализована структурированная схема `IntentParseResult` и гибридный вызов `aparse_intent_with_nlu` (`FreeAIRouter().chat_structured` онлайн + детерминированный RU/KK/EN-парсер и `parse_natural_deadline` офлайн) с поддержкой многошагового переноса/закрытия задач, модерации черновиков чатов (`Draft & Approve` + **Zero Cross-Origin Leakage**), одношаговых уточнений и Gate A `provenance.require` / `origin_tombstones` перед любым чтением и изменением расписания.

### 2.2. Точка расширения №2 — Этап 2: Personal QR Bridges (`Telegram MTProto QR` + `WhatsApp Web`)
- **Текущий изолированный каркас:** `app/api_personal.py` (`router` `/api/personal/telegram`) + `app/personal_telegram.py` (`PersonalTelegram`) работают строго на loopback-устройстве (`KNOWLY_NODE_ROLE=device`, `KNOWLY_AUTH_MODE=local`) за явным флагом `KNOWLY_PERSONAL_QR_EXPERIMENT=1` и подписанными соглашениями (`app/personal_consent_signatures.py`).
- **Порядок безопасного подключения к чат-контуру:**
  1. Адаптер `PersonalTelegram` и будущий мост WhatsApp Web передают входящие события выбранных пользователем чатов в единые точки входа `aprocess_incoming_chat_message` (`app/chat_access_control.py`) и `aprocess_incoming_chat_attachment` (`app/chat_attachments.py`) с указанием соответствующего `platform`.
  2. Все новые диалоги из личных сессий по-прежнему создаются в `chat_permissions` строго в режиме `off` (opt-in по каждому чату).
  3. Исключён автоматический catch-up всей истории без отдельного подтверждения; все извлечённые задачи наследуют `origin` сообщения, а ответы/черновики изолируются правилом **Zero Cross-Origin Leakage** и `origin_tombstones`.

---

## 3. Структура документации и миграций
- `supabase/migrations/` — единственный канонический источник SQL-миграций (используется `app/migrate.py`).
- `docs/ARCHITECTURE_MAP.md` — актуальная карта архитектуры и точек расширения.
- `docs/reviews/` — история технических ревью и активный план разработки `DEVELOPMENT-PLAN-2026-10-26.md` (связан из `README.md` и `deploy/README.md`).
- `docs/archive/` — архив завершённых спринт-планов (`docs/archive/superpowers/`) и устаревших point-in-time handoff-заметок (`docs/archive/GEMINI_HANDOFF.md`).
