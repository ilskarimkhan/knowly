"""Zero-PII aggregate telemetry for the Knowly pilot chat-to-task and reply funnels."""

from __future__ import annotations

import time
from typing import Any

FUNNEL_METRICS: tuple[str, ...] = (
    "chat_candidates_extracted",
    "chat_attachments_processed",
    "cross_chat_duplicates_merged",
    "proposals_confirmed",
    "proposals_rejected",
    "drafts_created",
    "drafts_approved",
    "drafts_edited",
    "drafts_edited_and_approved",
    "drafts_rejected",
    "auto_replies_sent",
    "auto_replies_rate_limited",
)
_FUNNEL_METRIC_SET = frozenset(FUNNEL_METRICS)


def _safe_rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(float(numerator) / float(denominator), 3)


def record_funnel_event(c, user_id: str, metric_key: str, delta: int = 1) -> None:
    """Atomically increments an aggregate funnel metric without storing any PII."""
    if metric_key not in _FUNNEL_METRIC_SET:
        raise ValueError(f"Unsupported pilot funnel metric: {metric_key}")
    step = int(delta)
    if step <= 0:
        raise ValueError("delta must be positive")
    uid = str(user_id or "").strip()
    if not uid:
        raise ValueError("user_id is required")
    now = time.time()
    c.execute(
        "INSERT INTO pilot_funnel_counters(user_id, metric_key, count, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, metric_key) DO UPDATE SET "
        "count = pilot_funnel_counters.count + excluded.count, "
        "updated_at = excluded.updated_at",
        (uid, metric_key, step, now),
    )


def pilot_funnel_snapshot(c, user_id: str | None = None) -> dict[str, Any]:
    """Returns zero-PII aggregate counts and conversion rates across funnel steps."""
    counters: dict[str, int] = {key: 0 for key in FUNNEL_METRICS}
    if user_id:
        rows = c.execute(
            "SELECT metric_key, count FROM pilot_funnel_counters WHERE user_id=?",
            (str(user_id),),
        ).fetchall()
        scope = "authenticated_account"
    else:
        rows = c.execute(
            "SELECT metric_key, COALESCE(SUM(count), 0) AS count "
            "FROM pilot_funnel_counters GROUP BY metric_key"
        ).fetchall()
        scope = "global_aggregate"

    for row in rows:
        key = str(row["metric_key"])
        if key in counters:
            counters[key] = int(row["count"] or 0)

    prop_decided = counters["proposals_confirmed"] + counters["proposals_rejected"]
    drafts_approved_total = counters["drafts_approved"] + counters["drafts_edited_and_approved"]
    drafts_decided = drafts_approved_total + counters["drafts_rejected"]
    total_candidates = (
        counters["chat_candidates_extracted"] + counters["cross_chat_duplicates_merged"]
    )

    rates: dict[str, float | None] = {
        "proposal_confirm_rate": _safe_rate(counters["proposals_confirmed"], prop_decided),
        "draft_approve_rate": _safe_rate(drafts_approved_total, drafts_decided),
        "draft_edit_rate": _safe_rate(
            counters["drafts_edited_and_approved"], drafts_approved_total
        ),
        "duplicate_merge_rate": _safe_rate(
            counters["cross_chat_duplicates_merged"], total_candidates
        ),
    }
    return {
        "scope": scope,
        "counters": counters,
        "rates": rates,
    }
