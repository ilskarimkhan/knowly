"""Conservative checks for source text explicitly declaring a field unknown.

These checks are not a date parser or proof that the remaining fields are true.
They only add a review requirement and never remove existing uncertainty.
"""

import re

_NEGATION = (
    r"(?:не\s+(?:указан\w*|указал\w*|извест\w*|определ\w*|сообщ\w*)"
    r"|(?:указан\w*|определ\w*|сообщ\w*)\s+не\s+(?:был\w*|буд\w*)"
    r"|(?:not\s+(?:specified|given|provided|announced|known|set))"
    r"|(?:көрсетілмеген|белгісіз|анықталмаған|айтылмаған))"
)
_FIELDS = {
    "deadline": r"(?:срок\w*|дедлайн\w*|дат\w*\s+сдачи|deadline|due\s+date|мерзім\w*)",
    "duration_minutes": r"(?:длительност\w*|врем\w*\s+(?:работы|выполнения)|duration|time\s+(?:required|needed)|ұзақты\w*|орындау\s+уақыты)",
}
_PATTERNS = {
    field: re.compile(rf"\b{names}\b[^.!?\n]{{0,100}}?{_NEGATION}", re.IGNORECASE)
    for field, names in _FIELDS.items()
}


def explicitly_unknown(evidence):
    if not isinstance(evidence, str):
        return set()
    return {field for field, pattern in _PATTERNS.items() if pattern.search(evidence)}


def protect_action(action):
    if action.tool != "create_task":
        return action
    explicit = explicitly_unknown(action.evidence)
    fields = set(action.uncertain_fields) | explicit
    task = action.task.model_copy(update={field: None for field in explicit})
    return action.model_copy(update={"task": task, "uncertain_fields": sorted(fields)})
