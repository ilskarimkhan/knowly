"""Run the same deterministic backend checks locally and in CI, without live providers."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "docs/openapi.json"


def contract(refresh=False):
    from app.main import app

    schema = app.openapi()
    if refresh:
        CONTRACT.write_text(
            json.dumps(schema, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print("OpenAPI contract refreshed", flush=True)
        return True
    try:
        saved = json.loads(CONTRACT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = None
    if saved != schema:
        print(
            "OpenAPI contract is stale: run python -m tools.check_backend --refresh-contract",
            file=sys.stderr,
        )
        return False
    print("OpenAPI contract: OK", flush=True)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh-contract", action="store_true", help="Regenerate docs/openapi.json and exit"
    )
    args = parser.parse_args()
    if not contract(args.refresh_contract):
        return 1
    if args.refresh_contract:
        return 0
    commands = (
        ("Lint", ["-m", "ruff", "check", "app", "tests", "tools", "desktop", "deploy"]),
        (
            "Format",
            ["-m", "ruff", "format", "--check", "app", "tests", "tools", "desktop", "deploy"],
        ),
        ("Backend tests", ["-m", "unittest", "discover", "-s", "tests", "-v"]),
        ("Desktop smoke", ["tools/desktop_smoke.py"]),
    )
    for label, arguments in commands:
        print(label, flush=True)
        result = subprocess.run([sys.executable, *arguments], cwd=ROOT, check=False)
        if result.returncode:
            return result.returncode
    print(
        "Backend checks: OK. External services and model accuracy require separate acceptance.",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
