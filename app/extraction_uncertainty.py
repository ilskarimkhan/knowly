"""Conservative checks for unsupported fields in source-backed proposals.

These checks are not a date parser or proof that the remaining fields are true.
They only add a review requirement and never remove existing uncertainty. Some
valid wording will require manual correction when no supported cue is found.
"""

import re

_NEGATION = (
    r"(?:не\s+(?:указан\w*|указал\w*|извест\w*|определ\w*|сообщ\w*)"
    r"|(?:указан\w*|определ\w*|сообщ\w*)\s+не\s+(?:был\w*|буд\w*)"
    r"|(?:not\s+(?:specified|given|provided|announced|known|set)|tbd|soon)"
    r"|(?:көрсетілмеген|белгісіз|анықталмаған|айтылмаған|кейінірек)|позже)"
)
_FIELDS = {
    "deadline": r"(?:срок\w*|дедлайн\w*|дат\w*\s+сдачи|deadline|due\s+date|мерзім\w*)",
    "duration_minutes": r"(?:длительност\w*|врем\w*\s+(?:работы|выполнения)|duration|time\s+(?:required|needed)|ұзақты\w*|орындау\s+уақыты)",
}
_PATTERNS = {
    field: re.compile(rf"\b{names}\b[^.!?\n]{{0,100}}?{_NEGATION}", re.IGNORECASE)
    for field, names in _FIELDS.items()
}
_DATE_CUE = re.compile(
    r"(?:\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?\b"
    r"|\b\d{1,2}:\d{2}\b|\b(?:сегодня|завтра\w*|послезавтра\w*|срок\s+сегодня"
    r"|понедельник\w*|вторник\w*|сред(?:а|у|е|ы|ой|ою)|четверг\w*|пятниц\w*|суббот\w*|воскресень\w*"
    r"|январ\w*|феврал\w*|март\w*|апрел\w*|ма[йяе]|июн\w*|июл\w*|август\w*"
    r"|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*|today|tomorrow|tonight"
    r"|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
    r"|january|february|march|april|may|june|july|august|september|october|november|december"
    r"|бүгін\w*|ертең\w*|бүрсігүні\w*|дүйсенбі\w*|сейсенбі\w*|сәрсенбі\w*"
    r"|бейсенбі\w*|жұма\w*|сенбі\w*|жексенбі\w*|қаңтар\w*|ақпан\w*|наурыз\w*"
    r"|сәуір\w*|мамыр\w*|маусым\w*|шілде\w*|тамыз\w*|қыркүйек\w*|қазан\w*"
    r"|қараша\w*|желтоқсан\w*)\b"
    r"|\b(?:через|in)\s+(?:\d+|один|одна|два|две|три|четыре|пять|one|two|three)\s+(?:дн\w*|недел\w*|day\w*|week\w*)\b)",
    re.IGNORECASE,
)
_MINUTES = re.compile(r"(?<![\d.,])\b(\d{1,3})\s*(?:мин(?:ут\w*)?|minutes?|mins?)\b", re.IGNORECASE)
_DURATION_CUE = re.compile(
    r"(?:\b\d{1,3}\s*(?:мин(?:ут\w*)?|minutes?|mins?|час\w*|ч|hours?|hrs?|сағат\w*|минут\w*)\b"
    r"|\b(?:полчаса|полтора\s+час\w*|half\s+an?\s+hour|жарты\s+сағат\w*)\b)",
    re.IGNORECASE,
)
_HOURS = re.compile(
    r"\b(?:\d+\s*(?:час\w*|ч|hours?|hrs?|сағат\w*)|полчаса|полтора\s+час\w*|half\s+an?\s+hour|жарты\s+сағат\w*)\b",
    re.IGNORECASE,
)
_MINUTE_RANGE = re.compile(
    r"\b\d+\s*(?:-|–|—|до|to)\s*\d+\s*(?:мин(?:ут\w*)?|minutes?|mins?)\b", re.IGNORECASE
)


def explicitly_unknown(evidence):
    if not isinstance(evidence, str):
        return set()
    return {field for field, pattern in _PATTERNS.items() if pattern.search(evidence)}


def review_fields(evidence, values):
    """Flag absent cues and a single clearly different whole-minute value."""
    fields = explicitly_unknown(evidence)
    text = evidence if isinstance(evidence, str) else ""
    if getattr(values, "deadline", None) is not None and not _DATE_CUE.search(text):
        fields.add("deadline")
    duration = getattr(values, "duration_minutes", None)
    if duration is not None:
        if not _DURATION_CUE.search(text):
            fields.add("duration_minutes")
        else:
            minutes = _MINUTES.findall(text)
            if _MINUTE_RANGE.search(text) or len(minutes) > 1:
                fields.add("duration_minutes")
            elif len(minutes) == 1 and not _HOURS.search(text):
                if int(minutes[0]) != duration:
                    fields.add("duration_minutes")
    return fields


_CORRECTION_CUES = re.compile(
    r"\b(?:правк\w*|исправлен\w*|перенос\w*|вместо|уточнен\w*|замен\w*|перенес\w*"
    r"|продлен\w*|отмен\w*|correction\w*|revision\w*|updated?|postpone\w*|reschedule\w*"
    r"|instead\s+of|түзету\w*|өзгерту\w*|ауыстыру\w*|ауыстырылд\w*|ұзартылд\w*|шегерілд\w*|кейінге\s+қалдырылд\w*)\b",
    re.IGNORECASE,
)


def has_correction_cues(text):
    if not isinstance(text, str):
        return False
    return bool(_CORRECTION_CUES.search(text))


def protect_action(action):
    if action.tool not in ("create_task", "update_task"):
        return action
    if action.tool == "create_task":
        required = review_fields(action.evidence, action.task)
        fields = set(action.uncertain_fields) | required
        task = action.task.model_copy(update={field: None for field in required})
        return action.model_copy(update={"task": task, "uncertain_fields": sorted(fields)})

    # Guard update_task against hallucinated deadlines and durations
    deadline = (
        action.deadline
        if action.deadline is not None
        else (action.task.deadline if action.task else None)
    )
    duration = (
        action.duration_minutes
        if action.duration_minutes is not None
        else (action.task.duration_minutes if action.task else None)
    )

    class _Values:
        pass

    vals = _Values()
    vals.deadline = deadline
    vals.duration_minutes = duration
    required = review_fields(action.evidence, vals)
    fields = set(action.uncertain_fields) | required
    updates = {"uncertain_fields": sorted(fields)}
    if "deadline" in required and action.deadline is not None:
        updates["deadline"] = None
    if "duration_minutes" in required and action.duration_minutes is not None:
        updates["duration_minutes"] = None
    if action.task:
        task_updates = {f: None for f in required if hasattr(action.task, f)}
        updates["task"] = action.task.model_copy(update=task_updates)
    return action.model_copy(update=updates)
