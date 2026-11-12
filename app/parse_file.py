"""Subprocess entrypoint. Never import this from the API process."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__":
    from app.local_process import child_limits

    child_limits(10)
    from app.documents import MAX_BYTES, parse_bytes

    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Too large")
    sys.stdout.buffer.write(
        json.dumps(parse_bytes(sys.argv[1], data), ensure_ascii=False).encode("utf-8")
    )
