import argparse
import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--input", type=Path, default=Path("work/security/dependencies.json"))
parser.add_argument("--output", type=Path, default=Path("work/security/dependency-review.json"))
args = parser.parse_args()
resolved = json.loads(args.input.read_text())["install"]
items = []
for package in resolved:
    meta = package["metadata"]
    name = meta["name"]
    version = meta["version"]
    entry = {
        "name": name,
        "version": version,
        "license_expression": meta.get("license_expression"),
        "license": (meta.get("license") or "")[:500],
        "license_classifiers": [
            s for s in meta.get("classifier", []) if s.startswith("License ::")
        ],
        "sha256": package["download_info"]["archive_info"].get("hashes", {}).get("sha256"),
    }
    try:
        with urllib.request.urlopen(
            f"https://pypi.org/pypi/{name}/{version}/json", timeout=15
        ) as response:
            data = json.load(response)
        entry["vulnerabilities"] = [
            {
                "id": v["id"],
                "aliases": v.get("aliases", []),
                "fixed_in": v.get("fixed_in", []),
                "link": v.get("link"),
                "withdrawn": v.get("withdrawn"),
            }
            for v in data.get("vulnerabilities", [])
        ]
    except Exception as error:
        entry["audit_error"] = type(error).__name__
    items.append(entry)
report = {
    "audited_at_utc": datetime.now(timezone.utc).isoformat(),
    "method": "pip dry-run resolution plus version-specific PyPI JSON vulnerability records; not a complete SCA guarantee",
    "environment": "Resolution environment recorded by the supplied pip report; optional extras depend on input",
    "packages": items,
}
args.output.parent.mkdir(parents=True, exist_ok=True)
args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
print(
    "Packages:",
    len(items),
    "with advisory records:",
    sum(bool(p.get("vulnerabilities")) for p in items),
    "lookup errors:",
    sum("audit_error" in p for p in items),
)
for p in items:
    print(
        p["name"],
        p["version"],
        p["license_expression"] or p["license_classifiers"] or p["license"][:80],
        [v["id"] for v in p.get("vulnerabilities", [])],
    )
