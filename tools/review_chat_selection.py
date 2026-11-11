"""Blind, local annotation and evaluation for permitted chat-selection fixtures.

This tool does not access a messenger, call an AI service, or establish rights.
"""

import argparse
import csv
import json
import math
import os
import random
import re
from datetime import timedelta
from pathlib import Path

from app.chat_selection import Message, select
from app.personal_rules import PersonalRules
from tools.eval_chat_selection import DEFAULT, NOW

FIELDS = (
    "case_id",
    "chat_id",
    "message_id",
    "age_hours",
    "reply_to",
    "outgoing",
    "text",
    "chat_rule",
    "judgment",
)
LABELS = {"important", "noise", "outside", "unsure"}


def _safe_text(value):
    # Reject spreadsheet formulas instead of modifying the source text.
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= 10000
        and not value.startswith(("\t", "\r", "\n"))
        and not value.lstrip().startswith(("=", "+", "-", "@"))
    )


def rows_for(cases):
    """Validate the bounded fixture and make reference rows without model labels."""
    if not isinstance(cases, dict) or not isinstance(cases.get("cases"), list):
        raise ValueError("Invalid fixture")
    if not 1 <= len(cases["cases"]) <= 100:
        raise ValueError("Invalid case count")
    rows, seen_cases = {}, set()
    for case in cases["cases"]:
        if not isinstance(case, dict):
            raise ValueError("Invalid case")
        ident, messages, rules = case.get("id"), case.get("messages"), case.get("rules")
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ident):
            raise ValueError("Invalid case ID")
        if ident in seen_cases or not isinstance(messages, list) or not 1 <= len(messages) <= 50:
            raise ValueError("Duplicate case or invalid message count")
        if not isinstance(rules, dict) or len(rules) > 30:
            raise ValueError("Invalid rules")
        try:
            parsed = PersonalRules.model_validate({"rules": list(rules.values())})
        except ValueError:
            raise ValueError("Invalid chat rules") from None
        if set(rules) != {rule.chat_id for rule in parsed.rules}:
            raise ValueError("Rule keys must match chat IDs")
        normalized_rules = {rule.chat_id: rule.model_dump() for rule in parsed.rules}
        seen_cases.add(ident)
        for item in messages:
            if not isinstance(item, dict):
                raise ValueError("Invalid message")
            chat, message_id, age = item.get("chat"), item.get("id"), item.get("hours")
            reply, outgoing, content = (
                item.get("reply_to"),
                item.get("outgoing", False),
                item.get("text"),
            )
            if (
                not isinstance(chat, str)
                or not re.fullmatch(r"-?[0-9]{1,20}", chat)
                or type(message_id) is not int
                or message_id <= 0
                or type(age) not in (int, float)
                or not math.isfinite(age)
                or not -168 <= age <= 10000
                or (reply is not None and (type(reply) is not int or reply <= 0))
                or type(outgoing) is not bool
                or not _safe_text(content)
            ):
                raise ValueError("Invalid or spreadsheet-unsafe message")
            key = (ident, chat, message_id)
            if key in rows:
                raise ValueError("Duplicate message")
            rows[key] = {
                "case_id": "case:" + ident,
                "chat_id": "chat:" + chat,
                "message_id": "msg:" + str(message_id),
                "age_hours": str(age),
                "reply_to": "msg:" + str(reply) if reply is not None else "",
                "outgoing": "yes" if outgoing else "no",
                "text": content,
                "chat_rule": json.dumps(
                    normalized_rules.get(chat), ensure_ascii=False, sort_keys=True
                ),
                "judgment": "",
            }
    return rows


def prepare(cases, output, *, seed=2026):
    reference = rows_for(cases)
    grouped = {}
    for (case, _, _), row in reference.items():
        grouped.setdefault(case, []).append(row)
    names = sorted(grouped)
    random.Random(seed).shuffle(names)
    # Keep each conversation together and chronologically ordered for context.
    rows = [
        row
        for name in names
        for row in sorted(
            grouped[name], key=lambda item: (-float(item["age_hours"]), item["message_id"])
        )
    ]
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return {
        "messages": len(rows),
        "existing_labels_included": False,
        "independence_verified": False,
    }


def read_review(cases, path):
    reference = rows_for(cases)
    by_display = {(r["case_id"], r["chat_id"], r["message_id"]): k for k, r in reference.items()}
    submitted = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("Unexpected columns")
        for row in reader:
            if None in row or any(row.get(key) is None for key in FIELDS):
                raise ValueError("Malformed row")
            key = by_display.get((row["case_id"], row["chat_id"], row["message_id"]))
            if key is None or key in submitted:
                raise ValueError("Unknown or duplicate message")
            if any(row[field] != reference[key][field] for field in FIELDS if field != "judgment"):
                raise ValueError("Fixture content or rules changed")
            label = row["judgment"].strip().lower()
            if label not in LABELS:
                raise ValueError("Every row needs an allowed judgment")
            submitted[key] = label
    if len(submitted) != len(reference):
        raise ValueError("Incomplete review")
    return submitted


def compare(cases, first, second):
    if Path(first).samefile(second):
        raise ValueError("Two separate review files are required")
    a, b = read_review(cases, first), read_review(cases, second)
    comparable = [key for key in a if "unsure" not in (a[key], b[key])]
    agreement = sum(a[key] == b[key] for key in comparable)
    return {
        "messages": len(a),
        "comparable": len(comparable),
        "agreement": agreement / len(comparable) if comparable else None,
        "disagreements": sum(a[key] != b[key] for key in comparable),
        "uncertain": len(a) - len(comparable),
        "independence_verified": False,
    }


def evaluate(cases, first, second):
    comparison = compare(cases, first, second)
    a, b = read_review(cases, first), read_review(cases, second)
    totals = {
        key: 0
        for key in (
            "important",
            "important_selected",
            "important_normal",
            "noise",
            "noise_normal",
            "outside",
            "outside_selected",
            "outside_context_inclusions",
            "excluded_from_scoring",
        )
    }
    missed, demoted = [], []
    for case in cases["cases"]:
        messages = [
            Message(
                item["chat"],
                item["id"],
                NOW - timedelta(hours=item["hours"]),
                item["text"],
                item.get("outgoing", False),
                item.get("reply_to"),
            )
            for item in case["messages"]
        ]
        chosen = {
            (item.chat_id, item.message_id): item
            for item in select(messages, rules=case["rules"], now=NOW, limit=50)
        }
        for item in case["messages"]:
            key = (case["id"], item["chat"], item["id"])
            label = a[key]
            if label == "unsure" or label != b[key]:
                totals["excluded_from_scoring"] += 1
                continue
            totals[label] += 1
            candidate = chosen.get((item["chat"], item["id"]))
            reference = {"case": case["id"], "chat": item["chat"], "id": item["id"]}
            if label == "important":
                if candidate:
                    totals["important_selected"] += 1
                    if candidate.priority == "normal":
                        totals["important_normal"] += 1
                    else:
                        demoted.append(reference)
                else:
                    missed.append(reference)
            elif label == "noise" and candidate and candidate.priority == "normal":
                totals["noise_normal"] += 1
            elif label == "outside" and candidate:
                totals["outside_selected"] += 1
        for candidate in chosen.values():
            for parent in candidate.context_ids:
                key = (case["id"], candidate.chat_id, parent)
                if a.get(key) == b.get(key) == "outside":
                    totals["outside_context_inclusions"] += 1
    rates = {
        "important_selected": totals["important_selected"] / totals["important"]
        if totals["important"]
        else None,
        "important_normal": totals["important_normal"] / totals["important"]
        if totals["important"]
        else None,
        "noise_normal": totals["noise_normal"] / totals["noise"] if totals["noise"] else None,
        "outside_selected": totals["outside_selected"] / totals["outside"]
        if totals["outside"]
        else None,
    }
    return {
        "comparison": comparison,
        "counts": totals,
        "rates": rates,
        "missed_important": missed,
        "demoted_important": demoted,
        "independence_verified": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "compare", "evaluate"))
    parser.add_argument("--cases", default=str(DEFAULT))
    parser.add_argument("--output")
    parser.add_argument("--first")
    parser.add_argument("--second")
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.action == "prepare" and args.output and not args.first and not args.second:
        result = prepare(cases, args.output)
    elif args.action in ("compare", "evaluate") and args.first and args.second and not args.output:
        result = globals()[args.action](cases, args.first, args.second)
    else:
        parser.error("prepare requires --output; compare/evaluate require --first and --second")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
