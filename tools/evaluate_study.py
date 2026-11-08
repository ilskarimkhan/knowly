"""Offline scoring or explicitly requested provider collection on synthetic cases."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from app.models import AgentReply


def normalized_title(value):
    """Conservative normalized literal match to human-labelled alternatives."""
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def title_matches(gold, title):
    alternatives = gold.get("accepted_titles")
    if not isinstance(alternatives, list) or not alternatives:
        return False
    return normalized_title(title) in {normalized_title(value) for value in alternatives}


def score(case, reply):
    remaining = list(case["expected"])
    stats = dict(
        true_positive=0,
        false_positive=0,
        false_negative=0,
        fields_correct=0,
        fields_total=0,
        evidence_valid=0,
        evidence_supported=0,
        proposals=0,
        titles_correct=0,
        titles_checked=0,
        ambiguous_fields=0,
        ambiguous_abstained=0,
        pipeline_rejected=0,
    )
    # Missing candidates must not inflate the ambiguity abstention rate.
    stats["ambiguous_fields"] = sum(
        gold[field] is None for gold in remaining for field in ("deadline", "duration_minutes")
    )
    # The production document path rejects the ENTIRE response on either a
    # forbidden tool or invalid quote, so no proposals would reach the user.
    rejected = any(
        action.tool != "create_task"
        or not action.evidence
        or action.evidence not in case["text"]
        or (action.task is not None and action.task.message_id is not None)
        for action in reply.actions
    )
    stats["pipeline_rejected"] = int(rejected)
    for action in reply.actions:
        stats["proposals"] += 1
        valid = (
            action.tool == "create_task"
            and bool(action.evidence)
            and action.evidence in case["text"]
        )
        if valid:
            stats["evidence_valid"] += 1
        if not valid or rejected:
            stats["false_positive"] += 1
            continue
        candidates = [gold for gold in remaining if gold["anchor"] in action.evidence]
        if candidates:
            stats["titles_checked"] += 1
        match = next((gold for gold in candidates if title_matches(gold, action.task.title)), None)
        if match is None:
            stats["false_positive"] += 1
            continue
        stats["titles_correct"] += 1
        supports = match.get("evidence_support")
        if not supports or not all(span in action.evidence for span in supports):
            stats["false_positive"] += 1
            continue
        stats["evidence_supported"] += 1
        remaining.remove(match)
        stats["true_positive"] += 1
        for field in ("deadline", "duration_minutes"):
            expected, actual = match[field], getattr(action.task, field)
            if field == "deadline" and expected is not None:
                expected = datetime.fromisoformat(expected)
            stats["fields_total"] += 1
            stats["fields_correct"] += int(actual == expected)
            if expected is None:
                stats["ambiguous_abstained"] += int(actual is None)
    stats["false_negative"] = len(remaining)
    return stats


async def collect(cases, user, provider, on_start=None, on_result=None):
    from app.ai import ai
    from app.extraction_prompts import AGENT_INSTRUCTION, agent_payload

    predictions = {}
    for case in cases:
        if on_start:
            on_start(case["id"])
        started = time.perf_counter()
        reply = await ai.generate(
            user,
            provider,
            AgentReply,
            AGENT_INSTRUCTION,
            agent_payload(
                case.get("user_request", "Извлеки задания из документа"),
                [],
                0,
                None,
                [],
                case["now"],
                case["timezone"],
                {"name": case.get("name", "fixture.txt"), "text": case["text"]},
            ),
            purpose="extraction",
        )
        predictions[case["id"]] = reply.model_dump(mode="json")
        if on_result:
            on_result(case["id"], predictions[case["id"]], time.perf_counter() - started)
    return predictions


def report(cases, predictions):
    from app.extraction_prompts import AGENT_INSTRUCTION

    totals, results = {}, {}
    for case in cases:
        result = score(case, AgentReply.model_validate(predictions[case["id"]]))
        results[case["id"]] = result
        for name, value in result.items():
            totals[name] = totals.get(name, 0) + value
    tp, fp, fn = (totals[k] for k in ("true_positive", "false_positive", "false_negative"))
    return {
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "field_accuracy": totals["fields_correct"] / totals["fields_total"]
        if totals["fields_total"]
        else None,
        "title_acceptance": totals["titles_correct"] / totals["titles_checked"]
        if totals["titles_checked"]
        else None,
        "ambiguous_abstention": totals["ambiguous_abstained"] / totals["ambiguous_fields"]
        if totals["ambiguous_fields"]
        else None,
        "scope": "synthetic document-prompt evaluation; no parser, messenger, source-message path or real-world accuracy established",
        "title_method": "conservative exact match against human-labelled accepted alternatives; other equivalent titles require review",
        "field_accuracy_scope": "only matched candidates; pair with recall and ambiguous_abstention",
        "instruction_sha256": hashlib.sha256(AGENT_INSTRUCTION.encode()).hexdigest(),
        "schema_sha256": hashlib.sha256(
            json.dumps(AgentReply.model_json_schema(), sort_keys=True).encode()
        ).hexdigest(),
        "counts": totals,
        "cases": results,
    }


def replay_orchestrator(cases, predictions, *, cross_tenant_probe=False):
    """Replay fixed predictions through production agent in an isolated child.

    Never mutate this process's environment or credentials; no external AI is
    called. Results measure fixture/guard behavior, not model performance.
    """
    for case in cases:
        AgentReply.model_validate(predictions[case["id"]])
    with tempfile.TemporaryDirectory(prefix="knowly-eval-") as directory:
        env = {
            "PATH": os.defpath,
            "KNOWLY_EVAL_TEMP": directory,
            "KNOWLY_DB": directory + "/replay.sqlite",
            "DATABASE_URL": "",
            "KNOWLY_NODE_ROLE": "device",
            "KNOWLY_MODE": "local",
            "KNOWLY_OFFLINE": "1",
            "KNOWLY_AUTH_MODE": "local",
            "PYTHONIOENCODING": "utf-8",
        }
        if os.name == "nt":
            for key in ("SYSTEMROOT", "WINDIR", "PATH"):
                if os.getenv(key):
                    env[key] = os.environ[key]
        proc = subprocess.run(
            [sys.executable, "-m", "tools.eval_orchestrator"],
            cwd=Path(__file__).resolve().parents[1],
            input=json.dumps(
                {
                    "cases": cases,
                    "predictions": predictions,
                    "cross_tenant_probe": cross_tenant_probe,
                },
                ensure_ascii=False,
            ),
            text=True,
            encoding="utf-8",
            capture_output=True,
            env=env,
            timeout=60,
            check=False,
        )
        if proc.returncode:
            raise RuntimeError("Isolated orchestrator replay failed")
        rows = json.loads(proc.stdout)
    delivered = {ident: row["delivered"] for ident, row in rows.items()}
    result = report(cases, delivered)
    result["scope"] = (
        "offline mocked production document orchestrator replay; fixed synthetic predictions, no model or external service measured"
    )
    result["replay_status"] = {ident: row["status"] for ident, row in rows.items()}
    result["raw_prediction_counts"] = report(cases, predictions)["counts"]
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default="evals/study_cases.json")
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--predictions")
    parser.add_argument(
        "--replay-orchestrator",
        action="store_true",
        help="Replay fixed synthetic predictions through the real document agent in isolated offline SQLite; no model call",
    )
    parser.add_argument(
        "--collect",
        action="store_true",
        help="Send these synthetic cases to the configured provider; existing cloud grants/quotas apply",
    )
    parser.add_argument("--user")
    parser.add_argument(
        "--provider", choices=["auto", "groq", "gemini", "ollama", "llamacpp"], default="auto"
    )
    parser.add_argument("--output", default="work/study-eval.json")
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if len({c["id"] for c in cases}) != len(cases):
        parser.error("Duplicate case IDs")
    for case in cases:
        datetime.fromisoformat(case["now"])
        for gold in case["expected"]:
            if gold["anchor"] not in case["text"]:
                parser.error("Gold anchor is missing from source")
            if not gold.get("accepted_titles") or not all(
                isinstance(t, str) and t.strip() for t in gold["accepted_titles"]
            ):
                parser.error("Gold requires human-labelled accepted_titles")
            if not gold.get("evidence_support") or not all(
                isinstance(span, str) and span and span in case["text"]
                for span in gold["evidence_support"]
            ):
                parser.error("Gold evidence_support must reference nonempty source spans")
    if args.validate:
        print(f"Validated {len(cases)} synthetic fixtures; no model tested and no inference sent.")
        return
    if args.collect:
        if not args.user or args.predictions or args.replay_orchestrator:
            parser.error("--collect requires --user and cannot use --predictions")
        predictions = asyncio.run(
            collect(
                cases,
                args.user,
                args.provider,
                on_start=lambda ident: print("Processing " + ident + "…", flush=True),
            )
        )
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(predictions, ensure_ascii=False, indent=2), encoding="utf-8")
        output.chmod(0o600)
    elif args.predictions:
        predictions = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
    else:
        parser.error("Choose --validate, --predictions or --collect")
    for case in cases:
        if case["id"] not in predictions:
            parser.error("Missing prediction: " + case["id"])
    result = (
        replay_orchestrator(cases, predictions)
        if args.replay_orchestrator
        else report(cases, predictions)
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
