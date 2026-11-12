"""Calibrated Spaced Repetition (FSRS-4.5 DSR memory model).

Implements the Difficulty-Stability-Retrievability (DSR) model to estimate card
retention probability and optimal review intervals, complementing the Leitner box schedule.

NOTE: Retrievability and stability are statistical estimates derived from user self-reports
and do NOT represent an objective evaluation or proof of knowledge/mastery.
"""

import math
from dataclasses import dataclass
from typing import Literal

Rating = Literal["again", "hard", "good", "easy"]
CardState = Literal["new", "learning", "review", "relearning"]

# Standard FSRS-4.5 default weight vector
DEFAULT_WEIGHTS = (
    0.4072,  # w0: S0(again)
    1.1829,  # w1: S0(hard)
    3.1262,  # w2: S0(good)
    15.4722,  # w3: S0(easy)
    7.2102,  # w4: D0 base
    0.5316,  # w5: D0 factor
    1.0651,  # w6: D delta
    0.0234,  # w7: D mean reversion
    1.6160,  # w8: S success power
    0.1544,  # w9: S stability power
    1.0824,  # w10: S retrievability factor
    1.9813,  # w11: S forget base
    0.0953,  # w12: S forget D power
    0.2975,  # w13: S forget S power
    0.2204,  # w14: S forget R factor
    0.2407,  # w15: S hard penalty
    2.9466,  # w16: S easy bonus
)

FACTOR = 19.0 / 81.0  # ~0.2345679 so that R(S, S) == 0.90
DECAY = -0.5
RATING_MAP = {"again": 1, "hard": 2, "good": 3, "easy": 4}
DEFAULT_TARGET_RETENTION = 0.90
INTERPRETATION = "fsrs_statistical_retention_estimate_not_guaranteed_mastery"


@dataclass(frozen=True)
class FSRSItem:
    stability: float
    difficulty: float
    retrievability: float
    interval_days: float
    state: CardState
    repetitions: int
    lapses: int
    last_reviewed_at: float

    def to_dict(self):
        return {
            "stability": round(self.stability, 2),
            "difficulty": round(self.difficulty, 2),
            "retrievability": round(self.retrievability, 4),
            "interval_days": round(self.interval_days, 2),
            "state": self.state,
            "repetitions": self.repetitions,
            "lapses": self.lapses,
            "last_reviewed_at": self.last_reviewed_at,
        }


def retrievability(elapsed_days: float, stability: float) -> float:
    """Calculate recall probability R(t, S) = (1 + FACTOR * t / S)^DECAY."""
    if elapsed_days <= 0 or stability <= 0:
        return 1.0
    val = (1.0 + FACTOR * (elapsed_days / stability)) ** DECAY
    return max(0.0, min(1.0, val))


def initial_difficulty(grade: int, w=DEFAULT_WEIGHTS) -> float:
    """D0(G) = w4 - e^(w5 * (G - 1)) + 1, clamped to [1, 10]."""
    d0 = w[4] - math.exp(w[5] * (grade - 1)) + 1.0
    return max(1.0, min(10.0, d0))


def initial_stability(grade: int, w=DEFAULT_WEIGHTS) -> float:
    """S0(G) = w[grade - 1]."""
    return max(0.1, w[grade - 1])


def next_difficulty(d: float, grade: int, w=DEFAULT_WEIGHTS) -> float:
    """Mean-reverted difficulty update clamped to [1, 10]."""
    d0_good = initial_difficulty(3, w)
    d_prime = w[7] * d0_good + (1.0 - w[7]) * (d - w[6] * (grade - 3))
    return max(1.0, min(10.0, d_prime))


def next_stability_success(s: float, d: float, r: float, grade: int, w=DEFAULT_WEIGHTS) -> float:
    """Stability growth on successful recall (grade >= 2)."""
    hard_penalty = w[15] if grade == 2 else 1.0
    easy_bonus = w[16] if grade == 4 else 1.0
    growth = (
        math.exp(w[8])
        * (11.0 - d)
        * (s ** (-w[9]))
        * (math.exp(w[10] * (1.0 - r)) - 1.0)
        * hard_penalty
        * easy_bonus
    )
    s_new = s * (1.0 + growth)
    bump = 0.15 if grade == 4 else (0.05 if grade == 3 else 0.0)
    return max(s + bump if grade >= 3 else 0.1, s_new)


def next_stability_forget(s: float, d: float, r: float, w=DEFAULT_WEIGHTS) -> float:
    """Stability reduction on lapse (grade == 1)."""
    s_forget = w[11] * (d ** (-w[12])) * (((s + 1.0) ** w[13]) - 1.0) * math.exp(w[14] * (1.0 - r))
    return max(0.1, min(s_forget, s))


def interval_for_retention(
    stability: float, target_retention: float = DEFAULT_TARGET_RETENTION
) -> float:
    """Compute optimal interval I(S, r) = (S / FACTOR) * (r^(1/DECAY) - 1)."""
    r = max(0.70, min(0.98, target_retention))
    if abs(r - 0.90) < 1e-6:
        return stability
    return (stability / FACTOR) * ((r ** (1.0 / DECAY)) - 1.0)


def step(
    prev: FSRSItem | None,
    rating: Rating,
    now: float,
    target_retention: float = DEFAULT_TARGET_RETENTION,
    w=DEFAULT_WEIGHTS,
) -> FSRSItem:
    """Calculate next FSRS memory state following a review rating."""
    grade = RATING_MAP.get(rating, 3)

    if prev is None:
        # Initial review of a new card
        s = initial_stability(grade, w)
        d = initial_difficulty(grade, w)
        r = 1.0
        state: CardState = "learning" if grade == 1 else "review"
        reps = 1
        lapses = 1 if grade == 1 else 0
    else:
        elapsed_days = max(0.0, (now - prev.last_reviewed_at) / 86400.0)
        r = retrievability(elapsed_days, prev.stability)
        d = next_difficulty(prev.difficulty, grade, w)
        if grade == 1:
            s = next_stability_forget(prev.stability, d, r, w)
            state = "relearning"
            lapses = prev.lapses + 1
        else:
            s = next_stability_success(prev.stability, d, r, grade, w)
            state = "review"
            lapses = prev.lapses
        reps = prev.repetitions + 1

    # Optimal interval
    if grade == 1:
        # Lapsed cards are repeated in 10 minutes (~0.00694 days)
        interval = 600.0 / 86400.0
    else:
        interval = max(1.0, interval_for_retention(s, target_retention))

    return FSRSItem(
        stability=s,
        difficulty=d,
        retrievability=r,
        interval_days=interval,
        state=state,
        repetitions=reps,
        lapses=lapses,
        last_reviewed_at=now,
    )


def card_retrievability_now(item: FSRSItem, now: float) -> float:
    """Current retention probability for an existing FSRS item at time now."""
    elapsed_days = max(0.0, (now - item.last_reviewed_at) / 86400.0)
    return retrievability(elapsed_days, item.stability)


def intervals_preview(
    prev: FSRSItem | None,
    now: float,
    target_retention: float = DEFAULT_TARGET_RETENTION,
) -> dict[str, float]:
    """Preview next review interval in days for each of the 4 ratings."""
    preview = {}
    for rating in ("again", "hard", "good", "easy"):
        res = step(prev, rating, now, target_retention)
        preview[rating] = round(res.interval_days, 2)
    return preview
