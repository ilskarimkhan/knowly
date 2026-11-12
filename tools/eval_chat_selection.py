"""Measure the offline prototype on labelled synthetic development examples."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.chat_selection import Message, select

DEFAULT = Path(__file__).resolve().parents[1] / "evals/chat_selection_cases.json"
NOW = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)


def evaluate(data):
    totals = {
        key: 0
        for key in (
            "important",
            "important_selected",
            "important_normal",
            "noise",
            "noise_low_or_omitted",
            "outside",
            "outside_selected",
            "outside_context_inclusions",
        )
    }
    missed, demoted = [], []
    seen_cases = set()
    for case in data["cases"]:
        if case["id"] in seen_cases or len(case["messages"]) > 50:
            raise ValueError("duplicate case or more than 50 messages")
        seen_cases.add(case["id"])
        messages = []
        labels = {}
        for item in case["messages"]:
            key = (item["chat"], item["id"])
            label = item["label"]
            if key in labels or label not in ("important", "noise", "outside"):
                raise ValueError("duplicate message or invalid label")
            labels[key] = label
            messages.append(
                Message(
                    item["chat"],
                    item["id"],
                    NOW - timedelta(hours=item["hours"]),
                    item["text"],
                    item.get("outgoing", False),
                    item.get("reply_to"),
                )
            )
        result = {
            (item.chat_id, item.message_id): item
            for item in select(messages, rules=case["rules"], now=NOW, limit=50)
        }
        for candidate in result.values():
            for parent_id in candidate.context_ids:
                if labels.get((candidate.chat_id, parent_id)) == "outside":
                    totals["outside_context_inclusions"] += 1
        for key, label in labels.items():
            totals[label] += 1
            candidate = result.get(key)
            reference = {"case": case["id"], "chat": key[0], "id": key[1]}
            if label == "important":
                if candidate:
                    totals["important_selected"] += 1
                    if candidate.priority == "normal":
                        totals["important_normal"] += 1
                    else:
                        demoted.append(reference)
                else:
                    missed.append(reference)
            elif label == "noise" and (candidate is None or candidate.priority == "low"):
                totals["noise_low_or_omitted"] += 1
            elif label == "outside" and candidate:
                totals["outside_selected"] += 1
    return {
        "scope": "synthetic development examples; not independent",
        "counts": totals,
        "missed_important": missed,
        "demoted_important": demoted,
    }


if __name__ == "__main__":
    print(
        json.dumps(
            evaluate(json.loads(DEFAULT.read_text(encoding="utf-8"))), ensure_ascii=False, indent=2
        )
    )
