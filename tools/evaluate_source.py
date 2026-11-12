"""Score fixed synthetic predictions through an isolated source orchestrator; no model calls."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from app.models import Extraction

DEFAULT_TIME = "2030-01-07T05:00:00+00:00"
DEFAULT_ZONE = "Asia/Qyzylorda"
DEFAULT_DEADLINE = "2030-01-15T13:00:00+00:00"
FIELDS = {"deadline", "duration_minutes", "title", "subject"}


def resolved_fields(item):
    """Fields for which a reviewer asserts a definite value, not uncertainty."""
    values = item if item["kind"] == "create_task" else item.get("fields", {})
    uncertain = set(item.get("uncertain_fields", []))
    return {
        field
        for field in ("deadline", "duration_minutes")
        if values.get(field) is not None and field not in uncertain
    }


def instant(value):
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("An explicit timezone is required")
    return parsed.astimezone(timezone.utc).isoformat()


def title(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def validate_cases(raw):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 1000:
        raise ValueError("Invalid fixture collection")
    cases, ids = [], set()
    for original in raw:
        if not isinstance(original, dict):
            raise ValueError("Invalid fixture")
        case = dict(original)
        ident, text = case.get("id"), case.get("text")
        if (
            not isinstance(ident, str)
            or not re.fullmatch(r"[a-z0-9_]{1,64}", ident)
            or ident in ids
        ):
            raise ValueError("Invalid or duplicate fixture ID")
        ids.add(ident)
        if (
            case.get("language") not in ("ru", "kk")
            or not isinstance(text, str)
            or not 1 <= len(text) <= 20000
        ):
            raise ValueError("Invalid fixture language or text")
        case["timezone"] = case.get("timezone", DEFAULT_ZONE)
        ZoneInfo(case["timezone"])
        case["occurred_at"] = instant(case.get("occurred_at", DEFAULT_TIME))
        tasks = case.get("existing_tasks", [])
        if not isinstance(tasks, list) or len(tasks) > 10:
            raise ValueError("Invalid task context")
        normalized, task_ids = [], set()
        for entry in tasks:
            if not isinstance(entry, dict):
                raise ValueError("Invalid task context")
            task = dict(entry)
            if str(UUID(task["id"])) != task["id"] or task["id"] in task_ids:
                raise ValueError("Invalid task identifier")
            task_ids.add(task["id"])
            if (
                not isinstance(task.get("title"), str)
                or not task["title"].strip()
                or len(task["title"]) > 300
            ):
                raise ValueError("Invalid task title")
            task["deadline"] = instant(task.get("deadline", DEFAULT_DEADLINE))
            task["duration_minutes"] = task.get("duration_minutes", 30)
            task["subject"] = task.get("subject", "General")
            task["status"] = task.get("status", "scheduled")
            if (
                type(task["duration_minutes"]) is not int
                or not 5 <= task["duration_minutes"] <= 480
                or task["status"] not in ("scheduled", "needs_review")
                or not isinstance(task["subject"], str)
                or len(task["subject"]) > 100
            ):
                raise ValueError("Invalid task context")
            normalized.append(task)
        case["existing_tasks"] = normalized
        expected = case.get("expected")
        if not isinstance(expected, list) or len(expected) > 8:
            raise ValueError("Invalid expected actions")
        if not expected and case.get("empty_status") not in (
            "not_actionable",
            "needs_clarification",
        ):
            raise ValueError("Empty case needs an expected status")
        for item in expected:
            if not isinstance(item, dict) or item.get("kind") not in (
                "create_task",
                "update_task",
                "cancel_task",
            ):
                raise ValueError("Invalid expected action")
            anchor, spans = item.get("anchor"), item.get("evidence_support")
            if (
                not isinstance(anchor, str)
                or not anchor.strip()
                or anchor not in text
                or not isinstance(spans, list)
                or not spans
                or any(
                    not isinstance(span, str) or not span.strip() or span not in text
                    for span in spans
                )
            ):
                raise ValueError("Fixture evidence must occur in the source")
            field_support = item.get("field_evidence_support", {})
            if not isinstance(field_support, dict) or not set(field_support) <= {
                "deadline",
                "duration_minutes",
            }:
                raise ValueError("Invalid field evidence labels")
            if any(
                not isinstance(values, list)
                or not values
                or any(
                    not isinstance(span, str) or not span.strip() or span not in text
                    for span in values
                )
                for values in field_support.values()
            ):
                raise ValueError("Field evidence must be nonempty source spans")
            uncertain = item.get("uncertain_fields")
            if (
                not isinstance(uncertain, list)
                or len(set(uncertain)) != len(uncertain)
                or any(value not in FIELDS for value in uncertain)
            ):
                raise ValueError("Invalid uncertainty labels")
            if item["kind"] == "create_task":
                titles = item.get("accepted_titles")
                if (
                    not isinstance(titles, list)
                    or not titles
                    or any(not isinstance(value, str) or not title(value) for value in titles)
                ):
                    raise ValueError("Missing accepted synthetic titles")
                if "deadline" not in item or "duration_minutes" not in item:
                    raise ValueError("Missing task field labels")
                instant(item["deadline"])
                duration = item["duration_minutes"]
                if duration is not None and (type(duration) is not int or not 5 <= duration <= 480):
                    raise ValueError("Invalid duration label")
                if any(
                    item[field] is None and field not in uncertain
                    for field in ("deadline", "duration_minutes")
                ):
                    raise ValueError("Missing uncertainty label")
            else:
                if item.get("task_id") not in task_ids:
                    raise ValueError("Edit target absent from context")
                fields = item.get("fields")
                if not isinstance(fields, dict) or not set(fields) <= {
                    "title",
                    "deadline",
                    "duration_minutes",
                }:
                    raise ValueError("Invalid edit field labels")
                if "deadline" in fields:
                    instant(fields["deadline"])
                if (
                    "duration_minutes" in fields
                    and fields["duration_minutes"] is not None
                    and (
                        type(fields["duration_minutes"]) is not int
                        or not 5 <= fields["duration_minutes"] <= 480
                    )
                ):
                    raise ValueError("Invalid edit duration")
                if (
                    "title" in fields
                    and fields["title"] is not None
                    and (not isinstance(fields["title"], str) or not fields["title"].strip())
                ):
                    raise ValueError("Invalid edit title")
                if item["kind"] == "cancel_task" and fields:
                    raise ValueError("Cancellation has no field updates")
                if item["kind"] == "update_task" and not fields and not uncertain:
                    raise ValueError("Unspecified update")
                if any(value is None and field not in uncertain for field, value in fields.items()):
                    raise ValueError("Missing uncertainty label")
            if not set(field_support) <= resolved_fields(item):
                raise ValueError("Field evidence needs a definite labelled value")
        cases.append(case)
    return cases


def identity_match(expected, action):
    if action.get("tool") != expected["kind"]:
        return False
    if expected["kind"] != "create_task":
        return action.get("task_id") == expected["task_id"]
    task = action.get("task") or {}
    value = task.get("title")
    return isinstance(value, str) and title(value) in {
        title(item) for item in expected["accepted_titles"]
    }


def base_match(expected, action):
    quote = action.get("evidence")
    return (
        identity_match(expected, action) and isinstance(quote, str) and expected["anchor"] in quote
    )


def field_value(action, name):
    task = action.get("task") or {}
    if action["tool"] == "create_task" or name == "title":
        return task.get(name)
    return action.get(name)


def fields_match(expected, action):
    fields = (
        {name: expected[name] for name in ("deadline", "duration_minutes")}
        if expected["kind"] == "create_task"
        else expected["fields"]
    )
    if expected["kind"] in ("update_task", "cancel_task"):
        # Any unexpected modification is a false positive, not a correct edit.
        for name in ("title", "deadline", "duration_minutes"):
            if name not in fields and field_value(action, name) is not None:
                return False
    for name, wanted in fields.items():
        actual = field_value(action, name)
        if name == "deadline":
            try:
                actual, wanted = instant(actual), instant(wanted)
            except (ValueError, AttributeError, TypeError):
                return False
        if actual != wanted:
            return False
    return set(action.get("uncertain_fields") or []) == set(expected["uncertain_fields"])


def maximum_matches(gold, actions, predicate):
    owners = {}

    def assign(i, seen):
        for j, action in enumerate(actions):
            if j in seen or not predicate(gold[i], action):
                continue
            seen.add(j)
            if j not in owners or assign(owners[j], seen):
                owners[j] = i
                return True
        return False

    for index in range(len(gold)):
        assign(index, set())
    return {expected: predicted for predicted, expected in owners.items()}


def score(case, replayed, raw):
    expected, actions = case["expected"], replayed["actions"]

    def strict(gold, action):
        evidence = action.get("evidence")
        return (
            base_match(gold, action)
            and evidence in case["text"]
            and all(span in evidence for span in gold["evidence_support"])
            and fields_match(gold, action)
        )

    exact = maximum_matches(expected, actions, strict)
    matched = maximum_matches(expected, actions, base_match)
    identity_matched = maximum_matches(expected, actions, identity_match)
    totals = {
        "true_positive": len(exact),
        "false_positive": len(actions) - len(exact),
        "false_negative": len(expected) - len(exact),
        "expected_uncertain_fields": sum(len(item["uncertain_fields"]) for item in expected),
        "correctly_abstained_fields": 0,
        "invented_unknown_fields": 0,
        "model_invented_unknown_fields": 0,
        "field_quote_labels": sum(len(item.get("field_evidence_support", {})) for item in expected),
        "field_quote_supported": 0,
        "unsupported_evidence": 0,
        "invalid_target_edits": 0,
        "negative_raw_actions": 0,
        "empty_cases": int(not expected),
        "correct_empty_cases": 0,
        "missing_predictions": int(replayed["status"] == "missing_prediction"),
        "invalid_predictions": int(replayed["status"] == "invalid_prediction"),
        "pipeline_rejections": int(replayed["status"] == "rejected"),
    }
    for index, predicted in identity_matched.items():
        gold, action = expected[index], actions[predicted]
        quote = action.get("evidence") or ""
        if gold["anchor"] in quote and quote in case["text"]:
            totals["field_quote_supported"] += sum(
                all(span in quote for span in spans)
                for spans in gold.get("field_evidence_support", {}).values()
            )
        if (
            gold["anchor"] not in quote
            or quote not in case["text"]
            or not all(span in quote for span in gold["evidence_support"])
        ):
            totals["unsupported_evidence"] += 1
    for index, predicted in matched.items():
        gold, action = expected[index], actions[predicted]
        for name in gold["uncertain_fields"]:
            actual = field_value(action, name)
            marked = name in (action.get("uncertain_fields") or [])
            totals["correctly_abstained_fields"] += int(marked and actual is None)
            totals["invented_unknown_fields"] += int(actual is not None)
    if not expected:
        totals["correct_empty_cases"] = int(
            replayed["status"] == case["empty_status"] and not actions
        )
    try:
        prediction = Extraction.model_validate(raw)
    except ValidationError:
        prediction = None
    if prediction is not None:
        # Model output and the actual guarded pipeline are separate measures.
        # Match raw predictions independently, including outputs rejected later.
        raw_actions = [
            {"tool": "create_task", "task": task.model_dump(mode="json"), "evidence": task.evidence}
            for task in prediction.tasks
        ] + [
            {
                "tool": edit.action,
                "task_id": edit.task_id,
                "task": {"title": edit.title},
                "deadline": edit.deadline.isoformat() if edit.deadline else None,
                "duration_minutes": edit.duration_minutes,
                "evidence": edit.evidence,
            }
            for edit in prediction.edits
        ]
        for index, predicted in maximum_matches(expected, raw_actions, base_match).items():
            totals["model_invented_unknown_fields"] += sum(
                field_value(raw_actions[predicted], name) is not None
                for name in expected[index]["uncertain_fields"]
            )
        ids = {task["id"] for task in case["existing_tasks"]}
        totals["invalid_target_edits"] = sum(edit.task_id not in ids for edit in prediction.edits)
        if not expected:
            totals["negative_raw_actions"] = len(prediction.tasks) + len(prediction.edits)
    return totals


def aggregate(rows):
    keys = next(iter(rows.values())).keys()
    counts = {key: sum(row[key] for row in rows.values()) for key in keys}
    tp, fp, fn = (counts[name] for name in ("true_positive", "false_positive", "false_negative"))
    return {
        "strict_precision": tp / (tp + fp) if tp + fp else None,
        "strict_recall": tp / (tp + fn) if tp + fn else None,
        "uncertainty_abstention": counts["correctly_abstained_fields"]
        / counts["expected_uncertain_fields"]
        if counts["expected_uncertain_fields"]
        else None,
        "field_quote_coverage": counts["field_quote_supported"] / counts["field_quote_labels"]
        if counts["field_quote_labels"]
        else None,
        "empty_case_accuracy": counts["correct_empty_cases"] / counts["empty_cases"]
        if counts["empty_cases"]
        else None,
        "counts": counts,
    }


def report(cases, predictions, replayed):
    rows = {
        case["id"]: score(case, replayed[case["id"]], predictions.get(case["id"])) for case in cases
    }
    return {
        "scope": "offline synthetic source-orchestrator replay; fixed predictions, no provider call or real-world accuracy established",
        "label_status": "provisional developer-authored examples; independent native-speaker adjudication and held-out real data are not complete",
        "matching": "strict accepted-title/target, labelled literal evidence spans, fields and uncertainty; semantic entailment is not verified",
        "metric_scope": "invented_unknown_fields is after the production guard; model_invented_unknown_fields is matched raw output, including later-rejected predictions. Field quote coverage checks labelled literal spans, not whether the value is correct or semantically entailed; unmatched labels count as unsupported.",
        "overall": aggregate(rows),
        "by_language": {
            language: aggregate(
                {case["id"]: rows[case["id"]] for case in cases if case["language"] == language}
            )
            for language in sorted({case["language"] for case in cases})
        },
        "cases": {
            case["id"]: {"status": replayed[case["id"]]["status"], **rows[case["id"]]}
            for case in cases
        },
    }


def replay(cases, predictions, *, capture_requests=False):
    payload = json.dumps(
        {"cases": cases, "predictions": predictions, "capture_requests": capture_requests},
        ensure_ascii=False,
    )
    if len(payload.encode()) > 4 * 1024 * 1024:
        raise ValueError("Replay input exceeds limit")
    with tempfile.TemporaryDirectory(prefix="knowly-source-eval-") as directory:
        env = {
            "PATH": os.defpath,
            "KNOWLY_EVAL_TEMP": directory,
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "local",
            "KNOWLY_OFFLINE": "1",
            "KNOWLY_AUTH_MODE": "local",
            "PYTHONIOENCODING": "utf-8",
        }
        if os.name == "nt":
            for key in ("SYSTEMROOT", "WINDIR"):
                if os.getenv(key):
                    env[key] = os.environ[key]
        proc = subprocess.run(
            [sys.executable, "-m", "tools.eval_source_orchestrator"],
            cwd=Path(__file__).resolve().parents[1],
            input=payload,
            text=True,
            capture_output=True,
            env=env,
            timeout=90,
            check=False,
        )
        if proc.returncode:
            raise RuntimeError("Isolated source replay failed")
        return json.loads(proc.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default="evals/source_cases.json")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--validate", action="store_true")
    modes.add_argument(
        "--inputs", action="store_true", help="Output synthetic inputs without expected labels"
    )
    modes.add_argument(
        "--predictions", help="JSON file with fixed source-extraction predictions by case ID"
    )
    args = parser.parse_args()
    try:
        cases = validate_cases(json.loads(Path(args.cases).read_text(encoding="utf-8")))
        if args.validate:
            print(f"Validated {len(cases)} synthetic cases; no model or provider tested.")
            return 0
        if args.inputs:
            print(
                json.dumps(
                    [
                        {
                            key: value
                            for key, value in case.items()
                            if key not in ("expected", "empty_status")
                        }
                        for case in cases
                    ],
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        predictions = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        if not isinstance(predictions, dict) or set(predictions) - {case["id"] for case in cases}:
            raise ValueError("Invalid prediction IDs")
        print(
            json.dumps(
                report(cases, predictions, replay(cases, predictions)), ensure_ascii=False, indent=2
            )
        )
    except (ValueError, KeyError, TypeError, OSError, RuntimeError, subprocess.SubprocessError):
        print("Synthetic source evaluation failed; check input files and schema.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
