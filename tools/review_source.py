"""Prepare blind source annotation and reconcile independent reviews offline."""

import argparse
import hashlib
import json
import re
import secrets
import sys
from pathlib import Path

from tools.evaluate_source import resolved_fields, validate_cases

VERSION = 1
INPUT_KEYS = {"id", "language", "text", "timezone", "occurred_at", "existing_tasks"}
REVIEW_KEYS = {"id", "expected", "empty_status"}


def digest(value):
    content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def prepare(inputs):
    if not isinstance(inputs, list) or not inputs:
        raise ValueError("Provide a nonempty list of unlabelled inputs")
    if any(not isinstance(case, dict) or set(case) - INPUT_KEYS for case in inputs):
        raise ValueError("Inputs must not contain labels or unexpected fields")
    provisional = [{**case, "expected": [], "empty_status": "not_actionable"} for case in inputs]
    normalized = validate_cases(provisional)
    cases, used = [], set()
    for case in normalized:
        ident = "case_" + secrets.token_hex(12)
        if ident in used:
            raise ValueError("Duplicate packet identifier")
        used.add(ident)
        cases.append({**{k: case[k] for k in INPUT_KEYS if k in case}, "id": ident})
    packet = {"version": VERSION, "cases": cases}
    return packet


def validate_packet(packet):
    if not isinstance(packet, dict) or set(packet) != {"version", "cases"}:
        raise ValueError("Invalid packet")
    if packet["version"] != VERSION or type(packet["version"]) is not int:
        raise ValueError("Invalid packet version")
    cases = packet["cases"]
    if not isinstance(cases, list) or not cases:
        raise ValueError("Empty packet")
    if any(
        not isinstance(case, dict)
        or set(case) != INPUT_KEYS
        or not isinstance(case.get("id"), str)
        or not re.fullmatch(r"case_[0-9a-f]{24}", case["id"])
        for case in cases
    ):
        raise ValueError("Invalid blind inputs")
    validate_cases([{**case, "expected": [], "empty_status": "not_actionable"} for case in cases])
    return {case["id"]: case for case in cases}


def template(packet):
    cases = validate_packet(packet)
    return {
        "version": VERSION,
        "packet_sha256": digest(packet),
        "reviewer": "",
        "judgments": [{"id": ident, "expected": None, "empty_status": None} for ident in cases],
    }


def labels(packet, review):
    cases = validate_packet(packet)
    if (
        not isinstance(review, dict)
        or set(review) != {"version", "packet_sha256", "reviewer", "judgments"}
        or review["version"] != VERSION
        or type(review["version"]) is not int
        or review["packet_sha256"] != digest(packet)
    ):
        raise ValueError("Review does not match packet")
    reviewer = review["reviewer"]
    if not isinstance(reviewer, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", reviewer):
        raise ValueError("Use a reviewer pseudonym")
    judgments = review["judgments"]
    if not isinstance(judgments, list) or len(judgments) != len(cases):
        raise ValueError("Incomplete review")
    result = {}
    for item in judgments:
        if not isinstance(item, dict) or set(item) != REVIEW_KEYS:
            raise ValueError("Invalid judgment")
        ident = item["id"]
        if ident not in cases or ident in result:
            raise ValueError("Unknown or duplicate judgment")
        expected, status = item["expected"], item["empty_status"]
        if expected is None:
            if status is not None:
                raise ValueError("Uncertain judgment cannot specify empty status")
            result[ident] = None
            continue
        if not isinstance(expected, list) or (expected and status is not None):
            raise ValueError("Invalid action judgment")
        candidate = {**cases[ident], "expected": expected}
        if not expected:
            candidate["empty_status"] = status
        validate_cases([candidate])
        result[ident] = {"expected": expected, "empty_status": status}
    return reviewer, result


def field_evidence_coverage(judgments):
    eligible = annotated = unreviewed = 0
    for decision in judgments.values():
        if decision is None:
            unreviewed += 1
            continue
        for item in decision["expected"]:
            fields = resolved_fields(item)
            eligible += len(fields)
            annotated += len(fields & set(item.get("field_evidence_support", {})))
    return {
        "eligible_fields": eligible,
        "annotated_fields": annotated,
        "missing_fields": eligible - annotated,
        "unreviewed_cases": unreviewed,
        "coverage": annotated / eligible if eligible else None,
    }


def compare(packet, first, second):
    reviewer_a, a = labels(packet, first)
    reviewer_b, b = labels(packet, second)
    if reviewer_a.casefold() == reviewer_b.casefold():
        raise ValueError("Reviewers must use distinct pseudonyms")
    differences = []
    comparable = 0
    matches = 0
    for ident in a:
        if a[ident] is not None and b[ident] is not None:
            comparable += 1
            matches += int(a[ident] == b[ident])
        if a[ident] is None or b[ident] is None or a[ident] != b[ident]:
            differences.append({"id": ident, "first": a[ident], "second": b[ident]})
    return {
        "packet_sha256": digest(packet),
        "reviewers": [reviewer_a, reviewer_b],
        "cases": len(a),
        "comparable": comparable,
        "exact_agreements": matches,
        "exact_agreement": matches / comparable if comparable else None,
        "differences": differences,
        "field_evidence_coverage": {
            "first": field_evidence_coverage(a),
            "second": field_evidence_coverage(b),
        },
        "independence_verified": False,
    }


def finalize(packet, first, second, adjudication=None, *, require_field_evidence=False):
    summary = compare(packet, first, second)
    _, a = labels(packet, first)
    _, b = labels(packet, second)
    decisions = None
    if summary["differences"]:
        if adjudication is None:
            raise ValueError("Disagreements require adjudication")
        adjudicator, decisions = labels(packet, adjudication)
        if adjudicator.casefold() in {name.casefold() for name in summary["reviewers"]}:
            raise ValueError("Adjudicator must use a distinct pseudonym")
    cases = validate_packet(packet)
    final = []
    for ident, case in cases.items():
        if a[ident] is not None and a[ident] == b[ident]:
            decision = a[ident]
            if decisions is not None and decisions[ident] != decision:
                raise ValueError("Adjudication changed an agreed case")
        else:
            decision = decisions[ident]
        if decision is None:
            raise ValueError("Unresolved adjudication")
        final.append(
            {
                **case,
                "expected": decision["expected"],
                **({"empty_status": decision["empty_status"]} if not decision["expected"] else {}),
            }
        )
    validate_cases(final)
    if require_field_evidence:
        decisions = {case["id"]: {"expected": case["expected"]} for case in final}
        if field_evidence_coverage(decisions)["missing_fields"]:
            raise ValueError("Field evidence is incomplete")
    return final


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--inputs", required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("template")
    p.add_argument("--packet", required=True)
    p.add_argument("--output", required=True)
    for command in ("compare", "finalize"):
        p = sub.add_parser(command)
        p.add_argument("--packet", required=True)
        p.add_argument("--first", required=True)
        p.add_argument("--second", required=True)
        if command == "finalize":
            p.add_argument("--adjudication")
            p.add_argument("--require-field-evidence", action="store_true")
            p.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            write_json(args.output, prepare(read_json(args.inputs)))
        elif args.command == "template":
            write_json(args.output, template(read_json(args.packet)))
        else:
            if Path(args.first).samefile(args.second):
                raise ValueError("Review files must be separate")
            packet, first, second = (
                read_json(getattr(args, name)) for name in ("packet", "first", "second")
            )
            if args.command == "compare":
                print(json.dumps(compare(packet, first, second), ensure_ascii=False, indent=2))
            else:
                if args.adjudication and any(
                    Path(args.adjudication).samefile(p) for p in (args.first, args.second)
                ):
                    raise ValueError("Adjudication file must be separate")
                decision = read_json(args.adjudication) if args.adjudication else None
                write_json(
                    args.output,
                    finalize(
                        packet,
                        first,
                        second,
                        decision,
                        require_field_evidence=args.require_field_evidence,
                    ),
                )
    except (ValueError, TypeError, KeyError, OSError):
        print(
            "Annotation processing failed; check packet, review, and output files.", file=sys.stderr
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
