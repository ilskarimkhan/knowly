# Контракт для отдельного фронтенда

Основной frontend разрабатывается отдельно; здесь есть только техническая desktop-оболочка и автономный viewer документов. Базовый URL задаётся окружением фронтенда. Все `/api/*` требуют Bearer; `/hooks/*` используют аутентификацию провайдера. Форматы запросов находятся в `openapi.json`. Ответы перечислены ниже; пока не все response schemas типизированы в OpenAPI.

## План и обновления

`GET /api/plan/today?plan_date=YYYY-MM-DD&view=day|week` возвращает UTC timestamps с offset и IANA timezone. День определяется timezone пользователя, не серверной датой. Число шагов зависит от задач и свободных окон: фиксированного предела в четыре шага нет. Одна сессия длится не более 45 минут. Показывайте `unscheduled` и `needs_review` из `/api/tasks` отдельно.

Дневной ответ: `{plan_date,timezone,steps:[{task_id,title,subject,start,end,duration_minutes,step_order,status}],unscheduled:[{task_id,reason,remaining_minutes}],persisted:false,revision}`. Недельный: `{days:[...],revision}`. Одна задача может занимать несколько сессий и дней; суммарные минуты учитывают актуальные сохранённые дни. Прошедшее занятие не считается выполненным без явного подтверждения. Активная проекция не показывает закончившиеся интервалы, сохраняет текущие и будущие и может заполнить свободные окна оставшейся работой. `active_projection:true,persisted:false` означает пересчитанный вид; история сохранённого плана при этом не перезаписывается.

Сохранение: `POST /api/plan/save` с `{plan_date,expected_version,expected_revision}`. Первый expected_version=0. При 409 обновите данные и предложите пользователю пересмотреть изменения. `GET /api/plan/saved/{date}` возвращает version и stale. Worker перестраивает stale snapshot по актуальным задачам и окнам, повышая version.

Наблюдение: опрашивайте `GET /api/changes?after=<cursor>` каждые несколько секунд во время активного экрана; храните `next_cursor`, а не количество событий. При событии задачи/расписания перечитайте задачи и план. Worker смотрит изменения примерно каждые 5 секунд. Push/SSE и мобильные push-уведомления пока отсутствуют.

## Задачи и агент

Сообщения источников дают кандидатов `needs_review`. Для подтверждения: `PATCH /api/tasks/{id}/status` с `scheduled`; выполнение — `completed`, отмена — `cancelled`. Показывайте confidence и исходное сообщение/дату. `GET /api/tasks/{id}` возвращает поля задачи и `revision` из одного снимка БД. Для исправления используйте `PATCH /api/tasks/{id}` с `expected_revision` и изменяемыми полями `title,duration_minutes,deadline,subject,exam_weight,not_before`. Срок и `not_before` должны включать timezone; `not_before:null` убирает ограничение. Остальные поля не принимают null. При 409 перечитайте задачу; не перезаписывайте чужую правку автоматически. Исправление сохраняет статус и происхождение, помечает исправленные поля цитаты и инвалидирует старый план. Оно не подтверждает кандидата автоматически.

Изменение названия/предмета при существующем учебном наборе возвращает `study_materials_may_be_outdated:true`. Предупреждение сохраняется при последующих чтениях/исправлениях, пока не появится новый набор. Предыдущие материалы и попытки не удаляются. Автоматическая замена и версионирование учебных наборов пока отсутствуют.

`POST /api/agent/chat` (также `/api/plan/write-changes`) принимает `{text,request_id,provider}`. request_id генерируется клиентом для одного отправления; при повторной отправке используйте тот же ID. Ответ: `{reply,proposal_id,base_revision,actions}`. Покажите предлагаемые действия пользователю. `POST /api/agent/proposals/{id}/apply` применяет их атомарно. Состояние плана могло измениться во время разговора: 409 означает, что нужно получить новое предложение. Текст ответа агента не является подтверждением выполнения.

Если при подтверждении обнаружены похожие задачи или совпадающие предложения, сервер возвращает 409 с `detail.code = DUPLICATE_REVIEW_REQUIRED` и не применяет пакет. Получите актуальный `GET /api/agent/proposals/{id}`, покажите `duplicate_suggestions` для конкретного индекса и предложите пользователю отдельное решение. Для сознательного добавления отправьте `POST /api/agent/proposals/{id}/apply-selected` с одним индексом в `indices`, текущим `expected_version`, соответствующим `review_token` из `review_tokens` и `acknowledge_duplicates: true`. При изменении состояния или ошибке токена перечитайте предложение и повторите просмотр. Повтор уже применённого действия возвращает прежний результат. Mini App использует аналогичное подтверждение; Telegram показывает отдельную кнопку. Сравнение названий эвристическое, ограничено первыми 500 существующих задач, а среди предложений проверяет совпадающие нормализованные названия и сроки; оно не гарантирует обнаружение всех повторов и может сообщить о разных заданиях.

Для черновиков доступны `GET /api/agent/proposals/{id}` и
`PATCH /api/agent/proposals/{id}/actions/{index}` с `expected_version` и уточняемыми
`title,deadline,duration_minutes`. Неизвестные срок/минуты остаются null, применение
запрещено до исправления. `GET /api/tasks/{id}/evidence` возвращает цитату, источник,
структурное расположение и `corrected_fields`. Повторное использование request_id
с другим запросом возвращает 409; ранее полученные ответы/предложения не обходят
отзыв разрешения на использованные документы.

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
3. `/api/study-station/{task_id}` → `{status:"ready",resource_id,content:{title,summary,slides,drills},stale}` либо pending. `stale:true` предупреждает об изменении содержания задачи после генерации. Правильные ответы не отдаются до submission.
4. `/submit-drill`: `{question_id,answer_index,request_id}` → `{correct,explanation,review_recommended}`. Индексы начинаются с нуля. Ошибки сохраняются в attempts; полноценная модель освоения темы ещё не вычисляется.
5. `/export/docx` и `/export/pptx` отдают файлы учебного набора. Они содержат конспект/слайды, но не скрытый ключ ответов. Существующий набор не перегенерируется автоматически, чтобы попытки не ссылались на изменившиеся вопросы.

## Ошибки и конфигурация

401 — обновить сессию/войти; 404 — ресурс не найден или принадлежит другому пользователю; 409 — конфликт версии/состояния; 413 — размер; 415 — формат; 422 — ошибки данных/OCR/низкая уверенность; 429 — квота; 502/503/504 — провайдер или его настройка. Без настроенных ключей показывайте понятное состояние подключения, а не «генерация идёт» бесконечно. Не логируйте Bearer и содержимое credentials запросов.


## Локальный runtime v0.3

Полный контракт режимов, consent и sync: [LOCAL.md](LOCAL.md). Все AI request providers теперь `auto|ollama|llamacpp|groq|gemini`, default `auto`. В local/hybrid это локальная модель; при ошибке облако не вызывается. `/api/runtime` даёт effective mode, OS/CPU/RAM и состояние inference runtimes; не показывайте hints как доказательство GPU acceleration.

Для desktop используйте `window.pywebview.api.bootstrap()`/пример `app/desktop_assets/bridge.js`. Изменения UI остаются в отдельной среде. `/api/documents/{id}/viewer` — автономный HTML: authenticated fetch → Blob URL; для скачивания используйте тот же подход. `/api/documents` перечисляет локально доступные документы. `PUT /api/documents/{id}/permissions` управляет дальнейшим retrieval; не обещайте удаление уже созданных материалов. DELETE document/task создаёт sync tombstone. Удаление оригинала выполняется job.

В sync UI обязательно покажите целевой cloud account и состав данных, затем получите явное включение. Конфликты не разрешаются молча; `keep=remote` для документа завершает загрузку оригинала при следующем run. Отдельные локальные профили нужны для разных аккаунтов. `/api/sync/status` сообщает pending, conflicts и deferred inbox; обновление Supabase access token выполняет frontend. Секреты сервисов в desktop не передаются.

`POST /api/jobs/{id}/retry` разрешён для failed replay-safe jobs после восстановления модели/разрешения; `delivery_unknown` нельзя повторять через этот endpoint. STT/TTS — отдельные вызовы, не realtime voice. Обрабатывайте 403 с кодами OFFLINE_MODE, CLOUD_PROFILE_REQUIRED, PROVIDER_DISABLED, PROVIDER_POLICY и CLOUD_CONSENT_REQUIRED как состояние настроек, без бесконечного retry.
