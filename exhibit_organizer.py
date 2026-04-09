#!/usr/bin/env python3
"""
Exhibit Organizer — Scans a directory for exhibit files, assigns sequential
exhibit labels (Exhibit 1, Exhibit 2, …), and renames them.

Usage:
    # Preview (dry run — default)
    python exhibit_organizer.py /path/to/exhibits

    # Actually rename
    python exhibit_organizer.py /path/to/exhibits --execute

    # Recursive + JSON export
    python exhibit_organizer.py /path/to/exhibits -r --execute --json results.json
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path


# Patterns that look like existing exhibit labels (case-insensitive).
# Matches things like "Exhibit A", "Exhibit_01", "Ex. 3", "EX-12", etc.
EXHIBIT_PATTERN = re.compile(
    r"(?i)^(exhibit|ex\.?)\s*[-_ ]?\s*([A-Z]|\d+)",
)


def natural_sort_key(path: Path):
    """Sort key that handles embedded numbers naturally (file2 < file10)."""
    parts = re.split(r"(\d+)", path.name)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def collect_files(directory: Path, recursive: bool):
    """Return a sorted list of files in *directory*."""
    if recursive:
        files = [p for p in directory.rglob("*") if p.is_file() and not p.name.startswith(".")]
    else:
        files = [p for p in directory.iterdir() if p.is_file() and not p.name.startswith(".")]
    return sorted(files, key=natural_sort_key)


def build_rename_plan(files: list[Path], directory: Path):
    """
    Produce a list of (old_path, new_path, label) tuples.

    Files that already carry an exhibit label are re-numbered in the order they
    appear; files without a label are also included so every file in the set
    gets a sequential exhibit number.
    """
    plan = []
    for idx, fpath in enumerate(files, start=1):
        label = f"Exhibit {idx}"
        stem = fpath.stem
        ext = fpath.suffix

        # Strip any existing exhibit prefix so we don't double-label.
        cleaned = EXHIBIT_PATTERN.sub("", stem).strip(" -_")
        if cleaned:
            new_name = f"{label} - {cleaned}{ext}"
        else:
            new_name = f"{label}{ext}"

        # Preserve the file's parent directory (matters in recursive mode).
        new_path = fpath.parent / new_name
        plan.append((fpath, new_path, label))
    return plan


def print_plan(plan: list, execute: bool):
    """Pretty-print the rename plan."""
    mode = "EXECUTE" if execute else "DRY RUN (preview)"
    print(f"\n{'='*60}")
    print(f"  Exhibit Organizer — {mode}")
    print(f"{'='*60}\n")

    if not plan:
        print("  No files found.\n")
        return

    max_old = max(len(str(old.name)) for old, _, _ in plan)
    for old, new, label in plan:
        status = " (no change)" if old == new else ""
        rel_old = old.name
        rel_new = new.name
        print(f"  {rel_old:<{max_old}}  ->  {rel_new}{status}")

    print(f"\n  Total: {len(plan)} file(s)\n")


def execute_renames(plan: list):
    """Perform the actual file renames. Returns list of results."""
    results = []
    for old, new, label in plan:
        if old == new:
            results.append({"old": str(old), "new": str(new), "status": "skipped", "label": label})
            continue
        # Handle collisions by appending a counter.
        final_new = new
        counter = 2
        while final_new.exists():
            final_new = new.parent / f"{new.stem} ({counter}){new.suffix}"
            counter += 1
        try:
            old.rename(final_new)
            results.append({"old": str(old), "new": str(final_new), "status": "renamed", "label": label})
        except OSError as e:
            results.append({"old": str(old), "new": str(final_new), "status": f"error: {e}", "label": label})
    return results


def main():
    parser = argparse.ArgumentParser(
        description="Organize and sequentially label exhibit files.",
    )
    parser.add_argument("directory", type=Path, help="Directory containing exhibit files.")
    parser.add_argument(
        "--execute",
        action="store_true",
        default=False,
        help="Actually rename files. Without this flag, only a preview is shown.",
    )
    parser.add_argument(
        "-r", "--recursive",
        action="store_true",
        default=False,
        help="Recurse into subdirectories.",
    )
    parser.add_argument(
        "--json",
        metavar="FILE",
        type=Path,
        default=None,
        help="Export results to a JSON file.",
    )
    args = parser.parse_args()

    if not args.directory.is_dir():
        print(f"Error: '{args.directory}' is not a directory.", file=sys.stderr)
        sys.exit(1)

    files = collect_files(args.directory, recursive=args.recursive)
    plan = build_rename_plan(files, args.directory)
    print_plan(plan, execute=args.execute)

    results = []
    if args.execute:
        results = execute_renames(plan)
        renamed = sum(1 for r in results if r["status"] == "renamed")
        skipped = sum(1 for r in results if r["status"] == "skipped")
        errors = sum(1 for r in results if r["status"].startswith("error"))
        print(f"  Done: {renamed} renamed, {skipped} skipped, {errors} error(s)\n")
    else:
        # In dry-run mode, still populate results for JSON export.
        results = [
            {"old": str(old), "new": str(new), "status": "pending", "label": label}
            for old, new, label in plan
        ]
        print("  Run with --execute to apply renames.\n")

    if args.json:
        with open(args.json, "w") as f:
            json.dump(results, f, indent=2)
        print(f"  Results written to {args.json}\n")


if __name__ == "__main__":
    main()
