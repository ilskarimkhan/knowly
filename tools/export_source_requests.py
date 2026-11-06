"""Capture production extraction inputs for blind synthetic cases without model calls."""

import argparse
import sys

from app.models import Extraction
from tools.evaluate_source import replay, validate_cases
from tools.review_source import digest, read_json, validate_packet, write_json


def export(packet):
    inputs = list(validate_packet(packet).values())
    cases = validate_cases(
        [{**case, "expected": [], "empty_status": "not_actionable"} for case in inputs]
    )
    predictions = {case["id"]: {"tasks": [], "edits": []} for case in cases}
    results = replay(cases, predictions, capture_requests=True)
    requests = []
    for case in cases:
        result = results[case["id"]]
        if result["model_calls"] != 1 or not result.get("request"):
            raise ValueError("Production request could not be captured")
        requests.append({"id": case["id"], **result["request"]})
    return {
        "version": 1,
        "packet_sha256": digest(packet),
        "schema": Extraction.model_json_schema(),
        "requests": requests,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packet", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        write_json(args.output, export(read_json(args.packet)))
    except (ValueError, TypeError, KeyError, OSError, RuntimeError):
        print("Could not export synthetic extraction requests.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
