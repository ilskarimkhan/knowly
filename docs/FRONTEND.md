# Контракт для отдельного фронтенда

Основной frontend разрабатывается отдельно; здесь есть только техническая desktop-оболочка и автономный viewer документов. Базовый URL задаётся окружением фронтенда. Все `/api/*` требуют Bearer; `/hooks/*` используют аутентификацию провайдера. Форматы запросов находятся в `openapi.json`. Ответы перечислены ниже; пока не все response schemas типизированы в OpenAPI.

## План и обновления

`GET /api/plan/today?plan_date=YYYY-MM-DD&view=day|week` возвращает UTC timestamps с offset и IANA timezone. День определяется timezone пользователя, не серверной датой. Не предполагайте ровно четыре шага: максимум четыре, минимум ноль. Показывайте `unscheduled` и `needs_review` из `/api/tasks` отдельно.

Дневной ответ: `{plan_date,timezone,steps:[{task_id,title,subject,start,end,step_order,status}],unscheduled:[{task_id,reason}],persisted:false,revision}`. Недельный: `{days:[...],revision}`; одна задача не назначается повторно в одном weekly preview. Сохранённые дни являются отдельными snapshots; глобальное резервирование задач между независимо сохраняемыми днями ещё не реализовано.

Сохранение: `POST /api/plan/save` с `{plan_date,expected_version,expected_revision}`. Первый expected_version=0. При 409 обновите данные и предложите пользователю пересмотреть изменения. `GET /api/plan/saved/{date}` возвращает version и stale. Worker перестраивает stale snapshot по актуальным задачам и окнам, повышая version.

Наблюдение: опрашивайте `GET /api/changes?after=<cursor>` каждые несколько секунд во время активного экрана; храните `next_cursor`, а не количество событий. При событии задачи/расписания перечитайте задачи и план. Worker смотрит изменения каждые 30 секунд. Push/SSE и мобильные push-уведомления пока отсутствуют.

## Задачи и агент

Сообщения источников дают кандидатов `needs_review`. Для подтверждения: `PATCH /api/tasks/{id}/status` с `scheduled`; выполнение — `completed`, отмена — `cancelled`. Фронтенд должен показать confidence, исходное сообщение/дату и предложить редактирование через создание корректной задачи, если извлечение неточное. Общий task edit endpoint пока не реализован.

`POST /api/agent/chat` (также `/api/plan/write-changes`) принимает `{text,request_id,provider}`. request_id генерируется клиентом для одного отправления; при повторной отправке используйте тот же ID. Ответ: `{reply,proposal_id,base_revision,actions}`. Покажите предлагаемые действия пользователю. `POST /api/agent/proposals/{id}/apply` применяет их атомарно. Состояние плана могло измениться во время разговора: 409 означает, что нужно получить новое предложение. Текст ответа агента не является подтверждением выполнения.

## Документы и полноэкранный режим

`POST /api/documents`: multipart `file`, максимум 10 MiB. Возвращает document id и защищённый preview URL. `/api/documents/{id}/preview`:

```json
{
  "kind":"slides",
  "pages":[{"title":"Slide 1","blocks":[{"type":"paragraph","text":"F=ma"}]}],
  "needs_ocr":false,
  "fidelity":"semantic_text",
  "supports_fullscreen":true
}
```

Для таблиц block имеет `{type:"table",rows:[["Пн","16:00"]]}`. Фронтенд рендерит текст безопасным text rendering, без вставки HTML из документа. Для slides переключает страницы, для document показывает прокрутку; кнопку fullscreen реализует через Fullscreen API с пользовательским действием. `supports_fullscreen` означает наличие данных для такого интерфейса, а не уже готовый браузерный режим.

Это семантический просмотр: шрифты, рисунки, анимация PowerPoint, порядок сложных плавающих блоков Word и точная пагинация не сохраняются. Для оригинальной вёрстки потребуется отдельный конвертер Office→PDF/изображения. Не передавайте private файлы публичному Office/Google viewer.

`GET /api/documents/{id}/download` возвращает оригинал. Загружайте через fetch с Bearer, затем создавайте временный Blob URL; не помещайте access token в query string. `Cache-Control` защищённых оригиналов запрещает общий кэш.

## Study Station

1. `POST /api/study-station/{task_id}/generate` с `{provider:"gemini"}` → 202 `{job_id}`.
2. Опрос `/api/jobs/{job_id}`: pending/running/completed/failed; отдельно delivery_unknown для исходящих сообщений.
3. `/api/study-station/{task_id}` → `{status:"ready",resource_id,content:{title,summary,slides,drills}}` либо pending. Правильные ответы не отдаются до submission.
4. `/submit-drill`: `{question_id,answer_index,request_id}` → `{correct,explanation,review_recommended}`. Индексы начинаются с нуля. Ошибки сохраняются в attempts; полноценная модель освоения темы ещё не вычисляется.
5. `/export/docx` и `/export/pptx` отдают файлы учебного набора. Они содержат конспект/слайды, но не скрытый ключ ответов. Существующий набор не перегенерируется автоматически, чтобы попытки не ссылались на изменившиеся вопросы.

## Ошибки и конфигурация

401 — обновить сессию/войти; 404 — ресурс не найден или принадлежит другому пользователю; 409 — конфликт версии/состояния; 413 — размер; 415 — формат; 422 — ошибки данных/OCR/низкая уверенность; 429 — квота; 502/503/504 — провайдер или его настройка. Без настроенных ключей показывайте понятное состояние подключения, а не «генерация идёт» бесконечно. Не логируйте Bearer и содержимое credentials запросов.


## Локальный runtime v0.3

Полный контракт режимов, consent и sync: [LOCAL.md](LOCAL.md). Все AI request providers теперь `auto|ollama|llamacpp|groq|gemini`, default `auto`. В local/hybrid это локальная модель; при ошибке облако не вызывается. `/api/runtime` даёт effective mode, OS/CPU/RAM и состояние inference runtimes; не показывайте hints как доказательство GPU acceleration.

Для desktop используйте `window.pywebview.api.bootstrap()`/пример `app/desktop_assets/bridge.js`. Изменения UI остаются в отдельной среде. `/api/documents/{id}/viewer` — автономный HTML: authenticated fetch → Blob URL; для скачивания используйте тот же подход. `/api/documents` перечисляет локально доступные документы. `PUT /api/documents/{id}/permissions` управляет дальнейшим retrieval; не обещайте удаление уже созданных материалов. DELETE document/task создаёт sync tombstone. Удаление оригинала выполняется job.

В sync UI обязательно покажите целевой cloud account и состав данных, затем получите явное включение. Конфликты не разрешаются молча; `keep=remote` для документа завершает загрузку оригинала при следующем run. Отдельные локальные профили нужны для разных аккаунтов. `/api/sync/status` сообщает pending, conflicts и deferred inbox; обновление Supabase access token выполняет frontend. Секреты сервисов в desktop не передаются.

`POST /api/jobs/{id}/retry` разрешён для failed replay-safe jobs после восстановления модели/разрешения; `delivery_unknown` нельзя повторять через этот endpoint. STT/TTS — отдельные вызовы, не realtime voice. Обрабатывайте 403 с кодами OFFLINE_MODE, CLOUD_PROFILE_REQUIRED, PROVIDER_DISABLED, PROVIDER_POLICY и CLOUD_CONSENT_REQUIRED как состояние настроек, без бесконечного retry.
