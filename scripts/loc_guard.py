#!/usr/bin/env python3
"""Fail production files above the per-file LOC ceiling (default 400)."""
from __future__ import annotations
import argparse, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXCLUDE_PARTS = {"tests", "__pycache__", ".git", ".sbeads", "fixtures"}

def production_files(root: pathlib.Path):
    for base in ("extension.py", "bridge_kernel", "bridge_slices"):
        p = root / base
        if p.is_file():
            yield p
        elif p.is_dir():
            for f in sorted(p.rglob("*.py")):
                if not any(part in EXCLUDE_PARTS for part in f.relative_to(root).parts):
                    yield f

def count_lines(path: pathlib.Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())

def check(root: pathlib.Path, limit: int) -> list[tuple[str, int]]:
    over = []
    for f in production_files(root):
        n = count_lines(f)
        if n > limit:
            over.append((str(f.relative_to(root)), n))
    return over

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--limit", type=int, default=400)
    args = ap.parse_args()
    over = check(pathlib.Path(args.root), args.limit)
    files = list(production_files(pathlib.Path(args.root)))
    if over:
        for f, n in over:
            print(f"LOC_GUARD_FAIL {f}: {n} > {args.limit}")
        return 1
    print(f"LOC_GUARD_OK {len(files)} files <= {args.limit} LOC")
    return 0

if __name__ == "__main__":
    sys.exit(main())
