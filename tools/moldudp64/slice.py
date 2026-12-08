#!/usr/bin/env python3
"""Copy a prefix of an uncompressed TotalView-ITCH 5.0 BinaryFILE.

The full recording stays where it is. Both replay hosts must receive this
same prefix. Do not commit the recording or the prefix.
"""

import argparse
import sys
from pathlib import Path

from protocol import copy_prefix


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="uncompressed BinaryFILE recording")
    parser.add_argument("dest", type=Path, help="prefix to write; replaced if it already exists")
    parser.add_argument("messages", type=int, help="number of leading messages to copy")
    args = parser.parse_args()
    if args.messages < 1:
        parser.error("message count must be positive")
    if not args.source.is_file():
        parser.error(f"source not found: {args.source}")
    if args.source.resolve() == args.dest.resolve():
        parser.error("source and destination must be different files")
    args.dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.dest.with_name(args.dest.name + ".partial")
    try:
        with args.source.open("rb") as source, temporary.open("wb") as dest:
            count = copy_prefix(source, dest, args.messages)
        temporary.replace(args.dest)
    except (OSError, ValueError) as error:
        temporary.unlink(missing_ok=True)
        print(f"slice: {error}", file=sys.stderr)
        return 1
    print(f"wrote {count} messages to {args.dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
