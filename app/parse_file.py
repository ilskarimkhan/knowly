"""Subprocess entrypoint. Never import this from the API process."""

import json
import resource
import sys

if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4 * 1024 * 1024, 4 * 1024 * 1024))
    from app.documents import MAX_BYTES, parse_bytes

    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Too large")
    print(json.dumps(parse_bytes(sys.argv[1], data), ensure_ascii=False))
