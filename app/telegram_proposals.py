"""Per-candidate review controls; applying one candidate never applies siblings."""

import re
from uuid import UUID

from fastapi import HTTPException

from app.db import db


def recognizes(action):
    if not isinstance(action, str) or len(action) > 62:
        return False
    parts = action.split(":")
    try:
        return (len(parts) == 2 and parts[0] == "p" and str(UUID(parts[1])) == parts[1]) or (
            len(parts) == 4
            and parts[0] in ("pa", "pd", "pr")
            and re.fullmatch("[0-7]", parts[1]) is not None
            and re.fullmatch("0|[1-9][0-9]{0,8}", parts[2]) is not None
            and str(UUID(parts[3])) == parts[3]
        )
    except ValueError:
        return False


def handle(user, action, binding, job_id=None):
    from app.agent import apply_proposal, discard_proposal_action, proposal_view
    from app.telegram_documents import continuation_markup
    from app.telegram_ui import (
        DraftScreen,
        bound,
        button,
        draft_card,
        inline,
        proposal_buttons,
        proposal_origins,
    )

    if not recognizes(action):
        raise HTTPException(400, "Unknown proposal control")
    with db() as c:
        if not binding or not bound(c, user, *binding):
            raise HTTPException(403, "Private chat no longer bound")
    parts = action.split(":")
    ident = parts[-1]
    if parts[0] in ("pa", "pd"):
        index, version = int(parts[1]), int(parts[2])
        with db() as c:
            view = proposal_view(c, user, ident)
            if index >= len(view["actions"]):
                raise HTTPException(404, "Action not found")
            duplicate = any(item["action_index"] == index for item in view["duplicate_suggestions"])
            if parts[0] == "pa" and duplicate:
                return draft_card(user, ident, index, c)
            token = view["review_tokens"][index] if parts[0] == "pd" else None
        apply_proposal(
            user,
            ident,
            binding,
            indices=[index],
            expected_version=version,
            review_token=token,
            acknowledge_duplicates=parts[0] == "pd",
        )
    elif parts[0] == "pr":
        discard_proposal_action(user, ident, int(parts[1]), int(parts[2]), binding)
        # Discard is possible after revocation; do not re-display source text.
        markup = inline([button("Остальные задания", "p:" + ident)], [button("🏠 Меню", "menu")])
        with db() as c:
            markup = continuation_markup(c, user, ident, markup)
        return "Задание пропущено. Уже добавленные задачи сохраняются.", markup
    with db() as c:
        view = proposal_view(c, user, ident)
        origins = proposal_origins(c, user, ident)
        rows = ["Проверка заданий"]
        for index, raw in enumerate(view["actions"]):
            title = (raw.get("task") or {}).get("title", raw["tool"])
            state = view["action_states"][index]
            label = {
                "pending": "ожидает проверки",
                "applied": "применено",
                "rejected": "пропущено",
            }[state]
            rows.append(f"{index + 1}. {title[:100]} — {label}")
        markup = proposal_buttons(ident, view["actions"], states=view["action_states"])
        markup = continuation_markup(c, user, ident, markup)
    return DraftScreen("\n\n".join(rows)[:3900], markup, origins)
