"""Isolated iCalendar parser entrypoint; arguments contain no secrets."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__":
    from app.local_process import child_limits

    child_limits(10)
    from app.calendar_parse import MAX_INPUT, parse

    print(
        json.dumps(parse(sys.stdin.buffer.read(MAX_INPUT + 1), *sys.argv[1:]), ensure_ascii=False)
    )
