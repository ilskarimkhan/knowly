"""Deterministic conflict detection CLI and diagnostic evaluation tool.

Usage:
  python -m tools.conflict_detection --user <user_id> --proposal <proposal_id>
  python -m tools.conflict_detection --user <user_id> --actions-json '[...]'
  python -m tools.conflict_detection --file <path_to_actions.json>
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.conflict_detector import ConflictReport, detect_all_conflicts  # noqa: E402
from app.db import db  # noqa: E402


def analyze_proposal(c, user_id: str, proposal_id: str) -> ConflictReport:
    row = c.execute(
        "SELECT actions FROM proposals WHERE id=? AND user_id=?", (proposal_id, user_id)
    ).fetchone()
    if not row:
        raise ValueError(f"Proposal {proposal_id} not found for user {user_id}")
    envelope = json.loads(row["actions"])
    actions = envelope.get("actions", [])
    return detect_all_conflicts(c, user_id, actions)


def analyze_raw_actions(c, user_id: str, raw_actions: list) -> ConflictReport:
    return detect_all_conflicts(c, user_id, raw_actions)


def main():
    parser = argparse.ArgumentParser(
        description="Deterministic conflict detection for agent actions"
    )
    parser.add_argument("--user", help="User ID to evaluate context for")
    parser.add_argument("--proposal", help="Proposal ID to analyze")
    parser.add_argument("--actions-json", help="Inline JSON array of Action objects")
    parser.add_argument("--file", help="Path to JSON file containing array of actions")
    args = parser.parse_args()

    user_id = args.user or "test-user"

    with db() as c:
        if args.proposal:
            report = analyze_proposal(c, user_id, args.proposal)
        elif args.actions_json:
            actions_data = json.loads(args.actions_json)
            report = analyze_raw_actions(c, user_id, actions_data)
        elif args.file:
            path = Path(args.file)
            actions_data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(actions_data, dict) and "actions" in actions_data:
                actions_data = actions_data["actions"]
            report = analyze_raw_actions(c, user_id, actions_data)
        else:
            parser.error("Must specify --proposal, --actions-json, or --file")

    result = {
        "has_errors": report.has_errors,
        "has_warnings": report.has_warnings,
        "conflict_count": len(report.conflicts),
        "conflicts": [c.model_dump() for c in report.conflicts],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(1 if report.has_errors else 0)


if __name__ == "__main__":
    main()
