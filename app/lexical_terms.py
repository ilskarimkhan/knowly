"""Bounded, approximate token matching for local lexical retrieval."""

import re
import unicodedata

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
STOP = frozenset(
    {
        "как",
        "что",
        "это",
        "для",
        "или",
        "между",
        "және",
        "мен",
        "the",
        "and",
        "what",
        "with",
    }
)


def terms(query):
    normalized = unicodedata.normalize("NFKC", query).casefold().replace("ё", "е")
    return list(
        dict.fromkeys(
            word for word in WORDS.findall(normalized) if len(word) >= 3 and word not in STOP
        )
    )[:40]


def score(query_terms, text):
    if not query_terms:
        return 0
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    words = set(WORDS.findall(normalized))
    # Prefix matching is intentionally restricted to longer Cyrillic words.
    # It is an approximate morphology heuristic, not semantic search.
    prefixes = {word[:6] for word in words if len(word) >= 7 and "а" <= word[0] <= "я"}
    return sum(
        2 if term in words else 1 if len(term) >= 7 and term[:6] in prefixes else 0
        for term in query_terms
    )
