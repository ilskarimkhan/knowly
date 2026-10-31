"""Bound, versioned Study Station screens. Reading never invokes a model."""

import json
import re
import time
from uuid import UUID

from fastapi import HTTPException

from app.db import changed, db, revision
from app.service import enqueue


def recognizes(action):
    if not isinstance(action, str):
        return False
    parts = action.split(":")
    try:
        if str(UUID(parts[-1])) != parts[-1]:
            return False

        def number(value, maximum):
            return bool(re.fullmatch(r"0|[1-9][0-9]{0,11}", value)) and int(value) <= maximum

        return (
            (len(parts) == 2 and parts[0] in ("st", "sr", "sy", "sj"))
            or (
                len(parts) == 4
                and parts[0] == "sm"
                and number(parts[1], 14)
                and number(parts[2], 99999)
            )
            or (len(parts) == 3 and parts[0] == "sg" and number(parts[1], 999999999999))
            or (
                parts[0] == "s"
                and (
                    (len(parts) == 4 and parts[1] in ("m", "l") and number(parts[2], 99999))
                    or (
                        len(parts) == 5
                        and parts[1] in ("q", "f")
                        and number(parts[2], 14)
                        and number(parts[3], 99999)
                    )
                )
            )
            or (
                len(parts) == 4
                and parts[0] == "sa"
                and number(parts[1], 14)
                and number(parts[2], 5)
            )
        )
    except (ValueError, IndexError):
        return False


def navigation(action):
    return recognizes(action) and not action.startswith(("sg:", "sy:", "sa:"))


def pages(text, limit=2800):
    """Bound Telegram UTF-16 length, preserving every character across pages."""
    result, page, size = [], [], 0
    for char in text:
        units = 2 if ord(char) > 0xFFFF else 1
        if size + units > limit:
            result.append("".join(page))
            page, size = [], 0
        page.append(char)
        size += units
    return result + ["".join(page)]


def _bound(c, user, binding):
    from app.privacy import active
    from app.telegram_navigation import access

    active(c, user)
    if not binding or not access(c, user, *binding):
        raise HTTPException(403, "Private chat no longer bound")


def _resource(c, user, ident):
    from app.study_station import load

    row = c.execute(
        "SELECT task_id FROM resources WHERE id=? AND user_id=?", (ident, user)
    ).fetchone()
    if not row:
        raise HTTPException(404, "Resource not found")
    return load(c, user, row["task_id"], expected_resource=ident)


def _screen(data, text, rows):
    from app.telegram_ui import DraftScreen, button, inline

    warning = "\n⚠️ Задача изменена: материалы могут быть устаревшими." if data["stale"] else ""
    return DraftScreen(
        "📚 Учебные материалы · созданы ИИ" + warning + "\n\n" + text,
        inline(*rows, [button("К материалам", "st:" + data["task"]["id"])]),
        data["origins"],
        {"task_id": data["task"]["id"], "resource_id": data["resource_id"]},
    )


def _home(c, user, task_id):
    from app.study_station import load
    from app.tasks import view
    from app.telegram_ui import button, inline

    task = view(c, user, task_id)
    if not c.execute(
        "SELECT 1 FROM resources WHERE task_id=? AND user_id=?", (task_id, user)
    ).fetchone():
        return (
            "📚 Учебные материалы\n\nМожно подготовить конспект, слайды и тренировочные вопросы. ИИ может ошибаться; сверяйте ответы с учебником. Генерация использует задачу и доступные учебные документы и расходует квоту ИИ.\n\nГотовых материалов пока нет.",
            inline(
                [button("Подготовить материалы", f"sg:{task['revision']}:{task_id}")],
                [button("Разрешение на учебные материалы", "sr:" + task_id)],
                [button("К задаче", "t:" + task_id)],
            ),
        )
    try:
        data = load(c, user, task_id)
    except HTTPException as error:
        if (
            not isinstance(error.detail, dict)
            or error.detail.get("code") != "STUDY_PROVENANCE_REQUIRED"
        ):
            raise
        return (
            "Источники этого старого учебного набора не сохранены, поэтому его просмотр закрыт. Нужен новый набор с проверенными источниками. Пересоздание таких наборов пока недоступно в боте.",
            inline([button("К задаче", "t:" + task_id)], [button("🏠 Меню", "menu")]),
        )
    ident = data["resource_id"]
    # No correctness/answer keys are included in an unopened question.
    answered = c.execute(
        "SELECT count(DISTINCT question_id) AS n FROM attempts WHERE user_id=? AND resource_id=?",
        (user, ident),
    ).fetchone()["n"]
    names = [
        " ".join(source["name"].split())[:80]
        for source in data["sources"]
        if source["kind"] == "document"
    ]
    if names:
        source_note = "\nДокументы среди источников: " + ", ".join(names[:3])
        if len(names) > 3:
            source_note += f" и ещё {len(names) - 3}"
    else:
        source_note = "\nДокументы среди записанных источников отсутствуют."
    if data.get("assignment_evidence"):
        source_note += f"\nИсходное задание: «{data['assignment_evidence']['quote'][:250]}»"
    return _screen(
        data,
        data["pack"].title
        + f"\n\nВопросов с ответом: {answered} из {len(data['pack'].drills)}. Это история тренировки, а не оценка освоения темы."
        + source_note
        + "\nИсточники набора не подтверждают каждое утверждение; проверяйте факты по исходным материалам.",
        [
            [button("📖 Конспект", f"s:m:0:{ident}"), button("🖼 Слайды", f"s:l:0:{ident}")],
            [button("🌿 Карта темы", f"sm:0:0:{ident}")],
            [button("🧩 Тренировка", f"s:q:0:0:{ident}")],
            [button("К задаче", "t:" + task_id)],
        ],
    )


def _attempt(c, user, resource, question):
    return c.execute(
        "SELECT correct FROM attempts WHERE user_id=? AND resource_id=? AND question_id=? ORDER BY created_at DESC,id DESC LIMIT 1",
        (user, resource, question),
    ).fetchone()


def handle(user, action, binding, job_id=None, requested_at=None):
    from app.study_station import submit
    from app.telegram_ui import button, inline

    if not recognizes(action):
        raise HTTPException(400, "Unknown study action")
    parts = action.split(":")
    mutating = parts[0] in ("sy", "sg", "sa")
    if mutating and not job_id:
        raise HTTPException(409, "A durable action request is required")
    if parts[0] == "sy":
        from app.runtime import check_provider_policy, require_network

        if not isinstance(requested_at, (int, float)) or not 0 <= time.time() - requested_at < 600:
            raise HTTPException(409, "Study consent request expired")
        require_network(user)
        check_provider_policy(user, "groq")
    with db(write=mutating) as c:
        if mutating:
            revision(c, user)
        _bound(c, user, binding)
        if parts[0] == "sr":
            from app.tasks import view

            view(c, user, parts[1])
            return (
                "Разрешить создание учебных материалов в Groq на 1 час?\n\nВ Groq будут переданы задача и найденные в ваших доступных документах фрагменты. ИИ подготовит конспект, слайды и вопросы. Это отдельное разрешение на учебные материалы. Генерация расходует квоту.\n\nМожно отозвать в настройках. Готовые материалы можно читать без нового обращения к ИИ, пока доступ к их источникам сохранён.",
                inline(
                    [button("Разрешаю на 1 час", "sy:" + parts[1])],
                    [button("Назад", "st:" + parts[1])],
                ),
            )
        if parts[0] == "sy":
            from app.tasks import view

            view(c, user, parts[1])
            profile = c.execute(
                "SELECT mode,age_group,country FROM runtime_preferences WHERE user_id=?", (user,)
            ).fetchone()
            if (
                not profile
                or profile["mode"] == "local"
                or profile["age_group"] != "adult"
                or profile["country"] == "unknown"
            ):
                raise HTTPException(403, "Adult cloud profile required")
            c.execute(
                "INSERT INTO cloud_grants VALUES(?,?,?,?) ON CONFLICT(user_id,provider,purpose) DO UPDATE SET expires_at=excluded.expires_at",
                (user, "groq", "study", requested_at + 3600),
            )
            changed(c, user, "privacy.cloud-granted")
            from app.telegram_ui import remember_effect

            remember_effect(c, user, job_id)
            return _home(c, user, parts[1])
        if parts[0] == "sg":
            from app.tasks import view

            task_id = parts[2]
            task = view(c, user, task_id)
            if c.execute(
                "SELECT 1 FROM resources WHERE user_id=? AND task_id=?", (user, task_id)
            ).fetchone():
                return _home(c, user, task_id)
            if task["revision"] != int(parts[1]):
                raise HTTPException(409, "Task changed; open study screen again")
            # Provider policy/grant is also rechecked by study_pack before inference.
            # Use the locked connection to avoid nesting a one-connection pool.
            grant = c.execute(
                "SELECT expires_at FROM cloud_grants WHERE user_id=? AND provider='groq' AND purpose='study'",
                (user,),
            ).fetchone()
            if not grant or grant["expires_at"] <= time.time():
                return "Для генерации нужно отдельное разрешение на учебные материалы.", inline(
                    [button("Просмотреть и разрешить", "sr:" + task_id)],
                    [button("Назад", "st:" + task_id)],
                )
            failures = c.execute(
                "SELECT count(*) AS n FROM jobs WHERE user_id=? AND kind='study' AND status='failed' AND dedupe_key LIKE ?",
                (user, "telegram-study:" + binding[0] + ":" + binding[1] + ":" + task_id + ":%"),
            ).fetchone()["n"]
            key = f"telegram-study:{binding[0]}:{binding[1]}:{task_id}:{parts[1]}:{failures}"
            ident = enqueue(
                c,
                user,
                "study",
                {
                    "task_id": task_id,
                    "provider": "groq",
                    "source_id": binding[0],
                    "channel_id": binding[1],
                    "requested_at": time.time(),
                },
                key,
            )
            from app.telegram_ui import remember_effect

            remember_effect(c, user, job_id)
            return (
                "⏳ Подготавливаю конспект, слайды и вопросы. Когда закончу, пришлю уведомление. Можно пользоваться другими разделами.",
                inline([button("Проверить состояние", "sj:" + ident)], [button("🏠 Меню", "menu")]),
            )
        if parts[0] == "sj":
            row = c.execute(
                "SELECT status,payload FROM jobs WHERE id=? AND user_id=? AND kind='study'",
                (parts[1], user),
            ).fetchone()
            payload = json.loads(row["payload"]) if row else {}
            if not row or (payload.get("source_id"), payload.get("channel_id")) != binding:
                raise HTTPException(404, "Study job not found")
            task_id = payload["task_id"]
            if row["status"] == "completed":
                return _home(c, user, task_id)
            text = (
                "Материалы ещё готовятся. Можно пользоваться другими разделами."
                if row["status"] in ("pending", "running")
                else "Генерация не завершена. Проверьте разрешение и откройте учебный экран, чтобы повторить запрос."
            )
            return text, inline(
                [button("Обновить состояние", action)],
                [button("Открыть учебный экран", "st:" + task_id)],
                [button("🏠 Меню", "menu")],
            )
        if parts[0] == "st":
            return _home(c, user, parts[1])
        data = _resource(c, user, parts[-1])
        pack, ident = data["pack"], data["resource_id"]
        if parts[0] == "sm":
            index, page = int(parts[1]), int(parts[2])
            if index >= len(pack.slides):
                raise HTTPException(422, "Branch not found")
            slide = pack.slides[index]
            content = pages(
                pack.title
                + "\n└ "
                + slide.title
                + "\n"
                + "\n".join("   • " + item for item in slide.bullets)
            )
            if page >= len(content):
                raise HTTPException(422, "Page not found")
            rows = []
            paging = ([button("← Страница", f"sm:{index}:{page - 1}:{ident}")] if page else []) + (
                [button("Страница →", f"sm:{index}:{page + 1}:{ident}")]
                if page + 1 < len(content)
                else []
            )
            branches = ([button("← Ветка", f"sm:{index - 1}:0:{ident}")] if index else []) + (
                [button("Ветка →", f"sm:{index + 1}:0:{ident}")]
                if index + 1 < len(pack.slides)
                else []
            )
            if paging:
                rows.append(paging)
            if branches:
                rows.append(branches)
            return _screen(
                data, f"🌿 Карта · ветка {index + 1}/{len(pack.slides)}\n\n" + content[page], rows
            )
        if parts[0] == "sa":
            index, selected = int(parts[1]), int(parts[2])
            if index >= len(pack.drills):
                raise HTTPException(422, "Question not found")
            question = pack.drills[index]
            if selected >= len(question.options):
                raise HTTPException(422, "Answer outside options")
            # First answer per question/version is stable across double clicks.
            if not _attempt(c, user, ident, question.id):
                submit(
                    c,
                    user,
                    data["task"]["id"],
                    question.id,
                    selected,
                    f"telegram-drill:{ident}:{index}",
                    expected_resource=ident,
                )
            parts = ["s", "f", str(index), "0", ident]
        mode, index = parts[1], int(parts[2])
        rows = []
        if mode in ("m", "l"):
            content = (
                pages(pack.summary)
                if mode == "m"
                else [
                    page
                    for i, slide in enumerate(pack.slides, 1)
                    for page in pages(
                        f"Слайд {i} из {len(pack.slides)}: {slide.title}\n\n"
                        + "\n".join("• " + bullet for bullet in slide.bullets)
                    )
                ]
            )
            if index >= len(content):
                raise HTTPException(422, "Page not found")
            text = (
                ("Конспект" if mode == "m" else "Слайды")
                + f" · страница {index + 1}/{len(content)}\n\n"
                + content[index]
            )
            rows.append(
                ([button("←", f"s:{mode}:{index - 1}:{ident}")] if index else [])
                + (
                    [button("→", f"s:{mode}:{index + 1}:{ident}")]
                    if index + 1 < len(content)
                    else []
                )
            )
        else:
            if index >= len(pack.drills):
                raise HTTPException(422, "Question not found")
            question, page = pack.drills[index], int(parts[3])
            old = _attempt(c, user, ident, question.id)
            if mode == "f" or old:
                if not old:
                    raise HTTPException(409, "Answer the question first")
                content = pages(
                    (
                        "✅ Ответ верный."
                        if old["correct"]
                        else "Пока неверно. Попробуйте разобрать объяснение."
                    )
                    + "\nПравильный ответ: "
                    + question.options[question.answer_index]
                    + "\n\n"
                    + question.explanation
                )
                mode = "f"
            else:
                content = pages(
                    question.question
                    + "\n\n"
                    + "\n".join(f"{i + 1}. {value}" for i, value in enumerate(question.options))
                )
            if page >= len(content):
                raise HTTPException(422, "Page not found")
            text = (
                f"Вопрос {index + 1}/{len(pack.drills)} · страница {page + 1}/{len(content)}\n\n"
                + content[page]
            )
            paging = (
                [button("← Страница", f"s:{mode}:{index}:{page - 1}:{ident}")] if page else []
            ) + (
                [button("Страница →", f"s:{mode}:{index}:{page + 1}:{ident}")]
                if page + 1 < len(content)
                else []
            )
            if paging:
                rows.append(paging)
            if mode == "q" and page + 1 == len(content):
                rows.extend(
                    [
                        [button("Вариант " + str(i + 1), f"sa:{index}:{i}:{ident}")]
                        for i in range(len(question.options))
                    ]
                )
            questions = ([button("← Вопрос", f"s:q:{index - 1}:0:{ident}")] if index else []) + (
                [button("Следующий вопрос →", f"s:q:{index + 1}:0:{ident}")]
                if index + 1 < len(pack.drills)
                else []
            )
            if questions:
                rows.append(questions)
        return _screen(data, text, [row for row in rows if row])


async def run(user, payload, request_id):
    """Compute lane only; safe, source-gated notification after persistence."""
    import asyncio

    from app.service import study_pack
    from app.telegram_ui import delivery_allowed

    binding = (payload["source_id"], payload["channel_id"])
    if (
        not isinstance(payload.get("requested_at"), (int, float))
        or not 0 <= time.time() - payload["requested_at"] < 600
    ):
        raise HTTPException(409, "Study request expired")

    def check():
        with db(read_only=True) as c:
            _bound(c, user, binding)

    await asyncio.to_thread(check)
    result = await study_pack(
        user,
        payload["task_id"],
        payload["provider"],
        binding=binding,
        expected_resource=payload.get("expected_resource"),
        regeneration_id=payload.get("regeneration_id"),
    )
    if payload.get("mini_app"):
        return result

    def notify():
        from app.telegram_ui import button, inline

        with db(write=True) as c:
            revision(c, user)
            _bound(c, user, binding)
            screen = _home(c, user, payload["task_id"])
            if not delivery_allowed(user, screen, c):
                return {"status": "discarded"}
            enqueue(
                c,
                user,
                "reply",
                {
                    "source_id": binding[0],
                    "channel_id": binding[1],
                    "text": "📚 Учебные материалы готовы. Конспект, слайды и тренировка доступны в карточке задачи.",
                    "reply_markup": inline(
                        [button("Открыть материалы", "st:" + payload["task_id"])]
                    ),
                    "ai_response": True,
                    "context_origins": screen.context_origins,
                    "study_resource": screen.study_resource,
                },
                "study-ready:" + request_id,
            )
        return result

    return await asyncio.to_thread(notify)
