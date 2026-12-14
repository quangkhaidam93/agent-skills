#!/usr/bin/env python3
"""Unified CLI entrypoint for code-reviewer skill scripts."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
SUBCOMMAND_MAP = {
    "prepare": SCRIPTS_DIR / "prepare_review_context.py",
    "env-sync": SCRIPTS_DIR / "check_env_sync.py",
    "export": SCRIPTS_DIR / "export_review_report.py",
}


def main() -> int:
    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        parser = argparse.ArgumentParser(
            prog="code-reviewer",
            description="Code review helper CLI (prepare, env-sync, export).",
        )
        sub = parser.add_subparsers(dest="subcommand", required=True)
        sub.add_parser("prepare", help="Prepare clean code-review scope, files, and diff")
        sub.add_parser("env-sync", help="Verify added/removed env config keys are synced")
        sub.add_parser("export", help="Sort review findings and export Markdown table")
        parser.parse_args(argv)
        return 0

    cmd = argv[0]
    target = SUBCOMMAND_MAP.get(cmd)
    if not target:
        print(f"Unknown subcommand '{cmd}'. Choose from: {', '.join(SUBCOMMAND_MAP)}", file=sys.stderr)
        return 2

    return subprocess.run([sys.executable, str(target), *argv[1:]], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
