"""Create a private observation key or compare two authenticated reports offline."""

import argparse
import json
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--create-key", metavar="PATH")
    actions.add_argument("--compare", nargs=2, metavar=("FIRST", "SECOND"))
    parser.add_argument("--key-file")
    args = parser.parse_args()
    try:
        from app.storage_observation import compare, create_key, read_key, read_snapshot

        if args.create_key:
            if args.key_file:
                raise ValueError("Unexpected key argument")
            create_key(args.create_key)
            print(json.dumps({"status": "created"}))
            return 0
        if not args.key_file:
            raise ValueError("Comparison key required")
        key = read_key(args.key_file)
        result = compare(
            key, read_snapshot(key, args.compare[0]), read_snapshot(key, args.compare[1])
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except Exception as error:
        print("Storage comparison failed (" + type(error).__name__ + ")", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
