"""Topic Mastery & Knowledge State Engine.

Aggregates FSRS memory state, review history, lapse patterns, and study
activity into a per-topic mastery estimate.  Each topic receives a normalised
score in [0.0, 1.0] and a human-readable status label.

NOTE: These scores are heuristic estimates based on user self-reported review
ratings and the FSRS statistical memory model.  They are NOT an objective
evaluation, certification, or proof of knowledge.  An independent assessment
with delayed testing and external verification is required before making any
claim about actual competence.
"""

import json
import time

from app.db import db
from app.fsrs import (
    DEFAULT_TARGET_RETENTION,
    FSRSItem,
    card_retrievability_now,
)
from app.privacy import active

INTERPRETATION = "heuristic_mastery_estimate_not_certified_competence"

# ── Status thresholds ──────────────────────────────────────────────────────
# Boundaries are deliberately conservative: a topic is only marked "mastered"
# when all its cards have uniformly high retention, low lapse rates, and a
# meaningful review history.

STATUS_THRESHOLDS = {
    "mastered": 0.85,  # high confidence, well-retained
    "practicing": 0.50,  # in progress, moderate retention
    "learning": 0.20,  # early stage
    # below 0.20 → "novice"
}

# Decay: if no card in a topic was reviewed within this many days, the topic
# status may regress to "stale" regardless of the computed score.
STALE_DAYS = 30.0


def _parse_fsrs_item(review_row):
    """Extract FSRSItem from the JSON result of a learning_reviews row."""
    try:
        res = json.loads(review_row["result"])
        if isinstance(res, dict) and "fsrs" in res:
            f = res["fsrs"]
            return FSRSItem(
                stability=float(f["stability"]),
                difficulty=float(f["difficulty"]),
                retrievability=float(f["retrievability"]),
                interval_days=float(f["interval_days"]),
                state=f["state"],
                repetitions=int(f["repetitions"]),
                lapses=int(f["lapses"]),
                last_reviewed_at=float(f["last_reviewed_at"]),
            )
    except Exception:
        pass
    return None


def _topic_score(cards_data, now):
    """Compute a single normalised mastery score for a topic.

    Factors (weighted sum, then clamped to [0, 1]):
      • mean_retrievability    (weight 0.50) – average current R across cards
      • review_coverage        (weight 0.20) – fraction of cards reviewed ≥ 1
      • success_rate           (weight 0.15) – 1 - (lapses / total_reviews)
      • maturity_ratio         (weight 0.15) – fraction of cards in "review" state
    """
    if not cards_data:
        return 0.0, "novice", None

    retrievabilities = []
    reviewed_count = 0
    total_reviews = 0
    total_lapses = 0
    matured = 0
    most_recent_review = None

    for card in cards_data:
        item = card["fsrs_item"]
        if item is not None:
            r = card_retrievability_now(item, now)
            retrievabilities.append(r)
            reviewed_count += 1
            total_reviews += item.repetitions
            total_lapses += item.lapses
            if item.state == "review" and item.stability >= 21.0:
                matured += 1
            if most_recent_review is None or item.last_reviewed_at > most_recent_review:
                most_recent_review = item.last_reviewed_at
        else:
            # Unreviewed card has no demonstrated retrievability yet
            retrievabilities.append(0.0)

    n = len(cards_data)

    # ── Component scores ───────────────────────────────────────────────
    mean_r = sum(retrievabilities) / n if n else 0.0
    coverage = reviewed_count / n if n else 0.0
    success = (1.0 - (total_lapses / total_reviews)) if total_reviews > 0 else 0.0
    maturity = matured / n if n else 0.0

    score = 0.50 * mean_r + 0.20 * coverage + 0.15 * max(0.0, success) + 0.15 * maturity
    score = max(0.0, min(1.0, score))

    # ── Status label ───────────────────────────────────────────────────
    days_since = (now - most_recent_review) / 86400.0 if most_recent_review else None

    if days_since is not None and days_since > STALE_DAYS and score < STATUS_THRESHOLDS["mastered"]:
        status = "stale"
    elif score >= STATUS_THRESHOLDS["mastered"]:
        status = "mastered"
    elif score >= STATUS_THRESHOLDS["practicing"]:
        status = "practicing"
    elif score >= STATUS_THRESHOLDS["learning"]:
        status = "learning"
    else:
        status = "novice"

    return round(score, 4), status, most_recent_review


def topic_mastery(user, subject_id=None, now=None):
    """Compute mastery state for each topic owned by the user.

    Returns a list of topic-level summaries sorted by score ascending
    (weakest topics first → "knowledge gaps" at the top).
    """
    now = time.time() if now is None else now
    with db(read_only=True) as c:
        active(c, user)

        # ── Fetch topics ───────────────────────────────────────────────
        if subject_id:
            from app.learning import owned

            owned(c, user, "learning_subjects", subject_id)
            topic_rows = c.execute(
                "SELECT t.id, t.name, t.subject_id, s.name AS subject_name "
                "FROM learning_topics t "
                "JOIN learning_subjects s ON s.id = t.subject_id AND s.user_id = t.user_id "
                "WHERE t.user_id=? AND t.subject_id=? "
                "ORDER BY t.name_key, t.id",
                (user, subject_id),
            ).fetchall()
        else:
            topic_rows = c.execute(
                "SELECT t.id, t.name, t.subject_id, s.name AS subject_name "
                "FROM learning_topics t "
                "JOIN learning_subjects s ON s.id = t.subject_id AND s.user_id = t.user_id "
                "WHERE t.user_id=? "
                "ORDER BY t.name_key, t.id",
                (user,),
            ).fetchall()

        if not topic_rows:
            return {
                "topics": [],
                "summary": _empty_summary(),
                "target_retention": DEFAULT_TARGET_RETENTION,
                "interpretation": INTERPRETATION,
            }

        topic_ids = [r["id"] for r in topic_rows]

        # ── Fetch cards ────────────────────────────────────────────────
        placeholders = ",".join("?" for _ in topic_ids)
        card_rows = c.execute(
            "SELECT id, topic_id, kind, box, due_at, archived "
            "FROM learning_cards WHERE user_id=? AND archived=0 AND topic_id IN ("
            + placeholders
            + ")",
            (user, *topic_ids),
        ).fetchall()

        # ── Fetch latest review per card ───────────────────────────────
        card_ids = [r["id"] for r in card_rows]
        latest_by_card = {}
        if card_ids:
            review_rows = c.execute(
                "SELECT card_id, result, reviewed_at FROM learning_reviews "
                "WHERE user_id=? ORDER BY reviewed_at DESC, id DESC",
                (user,),
            ).fetchall()
            for r in review_rows:
                cid = r["card_id"]
                if cid not in latest_by_card:
                    latest_by_card[cid] = r

        # ── Group cards by topic ───────────────────────────────────────
        cards_by_topic = {}
        for card in card_rows:
            tid = card["topic_id"]
            item = None
            lr = latest_by_card.get(card["id"])
            if lr:
                item = _parse_fsrs_item(lr)
            if tid not in cards_by_topic:
                cards_by_topic[tid] = []
            cards_by_topic[tid].append(
                {
                    "card_id": card["id"],
                    "kind": card["kind"],
                    "box": card["box"],
                    "due_at": card["due_at"],
                    "fsrs_item": item,
                }
            )

        # ── Compute per-topic mastery ──────────────────────────────────
        results = []
        for topic in topic_rows:
            tid = topic["id"]
            topic_cards = cards_by_topic.get(tid, [])
            score, status, last_review = _topic_score(topic_cards, now)

            card_count = len(topic_cards)
            due_count = sum(1 for cd in topic_cards if cd["due_at"] <= now)
            new_count = sum(1 for cd in topic_cards if cd["fsrs_item"] is None)
            lapse_count = sum(
                cd["fsrs_item"].lapses for cd in topic_cards if cd["fsrs_item"] is not None
            )

            results.append(
                {
                    "topic_id": tid,
                    "topic_name": topic["name"],
                    "subject_id": topic["subject_id"],
                    "subject_name": topic["subject_name"],
                    "score": score,
                    "status": status,
                    "card_count": card_count,
                    "due_count": due_count,
                    "new_count": new_count,
                    "total_lapses": lapse_count,
                    "last_reviewed_at": round(last_review, 2) if last_review else None,
                }
            )

        # Sort weakest first (ascending by score)
        results.sort(key=lambda r: (r["score"], r["topic_name"]))

        return {
            "topics": results,
            "summary": _compute_summary(results),
            "target_retention": DEFAULT_TARGET_RETENTION,
            "interpretation": INTERPRETATION,
        }


def _empty_summary():
    return {
        "total_topics": 0,
        "mastered": 0,
        "practicing": 0,
        "learning": 0,
        "novice": 0,
        "stale": 0,
        "weakest_topics": [],
        "average_score": None,
    }


def _compute_summary(results):
    if not results:
        return _empty_summary()

    counts = {"mastered": 0, "practicing": 0, "learning": 0, "novice": 0, "stale": 0}
    for r in results:
        if r["status"] in counts:
            counts[r["status"]] += 1

    avg = round(sum(r["score"] for r in results) / len(results), 4)

    # Weakest topics: up to 5 non-mastered topics with the lowest score
    weakest = [
        {
            "topic_id": r["topic_id"],
            "topic_name": r["topic_name"],
            "score": r["score"],
            "status": r["status"],
        }
        for r in results
        if r["status"] not in ("mastered",)
    ][:5]

    return {
        "total_topics": len(results),
        **counts,
        "weakest_topics": weakest,
        "average_score": avg,
    }
