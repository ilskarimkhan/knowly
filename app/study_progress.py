"""SQL projection of confirmed study time; task estimates remain unchanged.

All expressions use the task alias ``t`` and are evaluated in the task query's
snapshot. A trusted device mirror replaces its local ledger totals rather than
being added to them. Indexed scalar lookups avoid additional database trips.
"""


def _total(column):
    return (
        "COALESCE((SELECT dp."
        + column
        + " FROM device_task_progress dp WHERE dp.user_id=t.user_id AND dp.task_id=t.id),"
        "(SELECT SUM(ss."
        + ("minutes" if column == "studied_minutes" else "credited_minutes")
        + ") FROM study_sessions ss WHERE ss.user_id=t.user_id AND ss.task_id=t.id "
        "AND ss.voided_revision IS NULL),0)"
    )


STUDIED = _total("studied_minutes")
CREDITED = _total("credited_minutes")
REMAINING = f"CASE WHEN t.minutes>{CREDITED} THEN t.minutes-{CREDITED} ELSE 0 END"
SELECT_FIELDS = (
    f"{STUDIED} AS studied_minutes,{CREDITED} AS credited_minutes,{REMAINING} AS remaining_minutes"
)
