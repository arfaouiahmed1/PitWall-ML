#!/usr/bin/env python3
"""Compare two results/ directories number by number, within a relative tolerance.

CI regenerates the results and runs this against the committed copy, so a code
change that moves a published number fails until the new results are committed.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

# Provenance and wall-clock fields differ between runs by design.
IGNORED = {"git_sha", "p95_ms", "elapsed_seconds"}


def _walk(node: object, path: str = ""):
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in IGNORED:
                yield from _walk(value, f"{path}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _walk(value, f"{path}[{i}]")
    else:
        yield path, node


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("committed", type=Path)
    parser.add_argument("fresh", type=Path)
    parser.add_argument("--rel", type=float, default=0.02, help="relative tolerance")
    args = parser.parse_args()

    problems: list[str] = []
    for old_file in sorted(args.committed.glob("*.json")):
        new_file = args.fresh / old_file.name
        if not new_file.exists():
            problems.append(f"{old_file.name}: missing from fresh run")
            continue
        old = dict(_walk(json.loads(old_file.read_text(encoding="utf-8"))))
        new = dict(_walk(json.loads(new_file.read_text(encoding="utf-8"))))
        for key in sorted(old.keys() | new.keys()):
            a, b = old.get(key), new.get(key)
            numeric = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (a, b))
            same = math.isclose(a, b, rel_tol=args.rel, abs_tol=1e-9) if numeric else a == b
            if not same:
                problems.append(f"{old_file.name}{key}: committed {a!r} vs fresh {b!r}")
    for line in problems:
        print(line, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
