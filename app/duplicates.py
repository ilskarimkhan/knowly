"""Conservative suggestions only; similar titles are never merged automatically."""

import re
import unicodedata
from difflib import SequenceMatcher

from app.provenance import Reader


def normalize_title(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def suggestions(c, user, actions):
    rows = c.execute(
        "SELECT t.id,t.title,t.deadline,d.status FROM tasks t LEFT JOIN task_details d ON d.task_id=t.id AND d.user_id=t.user_id WHERE t.user_id=? AND (d.status IS NULL OR d.status<>'cancelled') ORDER BY t.deadline LIMIT 500",
        (user,),
    ).fetchall()
    candidates = [(row, normalize_title(row["title"])) for row in rows]
    policy = Reader(c, user)
    result = []
    for index, action in enumerate(actions):
        task = action.get("task") if action.get("tool") == "create_task" else None
        if not isinstance(task, dict) or not isinstance(task.get("title"), str):
            continue
        title = normalize_title(task["title"])
        if len(title) < 4:
            continue
        matches = []
        for row, candidate in candidates:
            if len(candidate) < 4:
                continue
            matcher = SequenceMatcher(None, title, candidate, autojunk=False)
            if matcher.real_quick_ratio() < 0.8 or matcher.quick_ratio() < 0.8:
                continue
            score = matcher.ratio()
            if score >= 0.8 and policy.allowed(policy.for_task(row["id"])):
                matches.append((score, row))
        for score, row in sorted(matches, key=lambda pair: (-pair[0], pair[1]["id"]))[:3]:
            result.append(
                {
                    "action_index": index,
                    "task_id": row["id"],
                    "title": row["title"],
                    "deadline": row["deadline"],
                    "status": row["status"],
                    "similarity": round(score, 3),
                }
            )
    return result
