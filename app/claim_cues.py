"""Non-authoritative warnings about surface differences, never fact checks."""

import re
import unicodedata
from collections import Counter

_NUMBER = re.compile(r"(?<!\w)\d+(?:[.,]\d+)?(?!\w)")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_NEGATION = frozenset({"не", "нет", "ни", "not", "no", "never", "емес", "жоқ"})


def claim_cues(claim, quote):
    """Return warnings, not a semantic verdict; punctuation and inflection may matter."""
    claim = unicodedata.normalize("NFKC", claim).casefold()
    quote = unicodedata.normalize("NFKC", quote).casefold()
    claim_sequence = [n.replace(",", ".") for n in _NUMBER.findall(claim)]
    quote_sequence = [n.replace(",", ".") for n in _NUMBER.findall(quote)]
    warnings = []
    if set(claim_sequence) - set(quote_sequence):
        warnings.append("numbers_not_in_quote")
    if (
        len(claim_sequence) >= 2
        and Counter(claim_sequence) == Counter(quote_sequence)
        and claim_sequence != quote_sequence
    ):
        warnings.append("number_order_differs")
    if bool(set(_WORD.findall(claim)) & _NEGATION) != bool(set(_WORD.findall(quote)) & _NEGATION):
        warnings.append("negation_differs")
    return warnings
