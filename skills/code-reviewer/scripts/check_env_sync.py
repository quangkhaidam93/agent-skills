#!/usr/bin/env python3
"""Check whether added or removed keys in environment config files are synced across sibling environments.

Value-only updates are ignored as sync errors and only surfaced as informational notes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

ENV_NAMES = (
    "dev",
    "development",
    "local",
    "qc",
    "qa",
    "uat",
    "stg",
    "staging",
    "sandbox",
    "prod",
    "production",
    "live",
)

CONFIG_EXTS = (".toml", ".yaml", ".yml", ".json", ".env", ".properties", ".ini", ".conf")
ENV_TOKEN_RE = re.compile(r"(?:^|[._-])(" + "|".join(ENV_NAMES) + r")(?:[._-]|$)", re.IGNORECASE)

TOML_SECTION_RE = re.compile(r"^\[([A-Za-z0-9_.-]+)\]\s*$")
KV_ASSIGN_RE = re.compile(r'^"?([A-Za-z0-9_.-]+)"?\s*[:=]')


def is_env_config_file(path_str: str) -> bool:
    """Return True if path looks like an environment-specific config file."""
    p = Path(path_str)
    name = p.name.lower()
    if name.startswith(".env"):
        return True
    if p.suffix.lower() not in CONFIG_EXTS:
        return False
    return bool(ENV_TOKEN_RE.search(p.stem))


def find_sibling_env_files(cwd: Path, env_file: str) -> list[Path]:
    """Find sibling environment config files in the same directory."""
    target = (cwd / env_file).resolve()
    parent = target.parent
    if not parent.is_dir():
        return []

    siblings: list[Path] = []
    for candidate in sorted(parent.iterdir()):
        if not candidate.is_file() or candidate.resolve() == target:
            continue
        if is_env_config_file(str(candidate)):
            siblings.append(candidate)
    return siblings


def extract_keys_from_file(file_path: Path) -> set[str]:
    """Extract config keys (including TOML section-qualified keys) from a config file."""
    keys: set[str] = set()
    section = ""
    for raw in file_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        sec_m = TOML_SECTION_RE.match(line)
        if sec_m:
            section = sec_m.group(1)
            keys.add(f"[{section}]")
            continue
        kv_m = KV_ASSIGN_RE.match(line)
        if kv_m:
            key = kv_m.group(1)
            keys.add(f"{section}.{key}" if section else key)
    return keys


def parse_diff_key_changes(diff_text: str) -> dict[str, dict[str, set[str]]]:
    """Parse added and removed keys per file from unified diff text."""
    per_file: dict[str, dict[str, set[str]]] = {}
    current_file: str | None = None
    section = ""

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            b_path = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else None
            current_file = b_path if (b_path and is_env_config_file(b_path)) else None
            section = ""
            if current_file and current_file not in per_file:
                per_file[current_file] = {"added_raw": set(), "removed_raw": set()}
            continue

        if not current_file or line.startswith("+++ ") or line.startswith("--- ") or line.startswith("@@"):
            continue

        body = line[1:].strip() if line and line[0] in ("+", "-", " ") else line.strip()
        if not body or body.startswith("#") or body.startswith("//"):
            continue

        sec_m = TOML_SECTION_RE.match(body)
        if sec_m:
            section = sec_m.group(1)
            token = f"[{section}]"
        else:
            kv_m = KV_ASSIGN_RE.match(body)
            if not kv_m:
                continue
            token = f"{section}.{kv_m.group(1)}" if section else kv_m.group(1)

        if line.startswith("+"):
            per_file[current_file]["added_raw"].add(token)
        elif line.startswith("-"):
            per_file[current_file]["removed_raw"].add(token)

    return per_file


def analyze_env_sync(cwd: Path, diff_text: str) -> dict[str, Any]:
    """Compare added/removed keys in changed env files against sibling env files."""
    changes = parse_diff_key_changes(diff_text)
    sync_gaps: list[dict[str, Any]] = []
    value_only_notes: list[dict[str, Any]] = []

    for env_file, buckets in changes.items():
        added_raw = buckets["added_raw"]
        removed_raw = buckets["removed_raw"]

        added_keys = sorted(added_raw - removed_raw)
        removed_keys = sorted(removed_raw - added_raw)
        updated_keys = sorted(added_raw & removed_raw)

        if updated_keys and not added_keys and not removed_keys:
            value_only_notes.append({"file": env_file, "updated_keys": updated_keys})
            continue

        if updated_keys:
            value_only_notes.append({"file": env_file, "updated_keys": updated_keys})

        siblings = find_sibling_env_files(cwd, env_file)
        for sibling in siblings:
            sib_rel = str(sibling.relative_to(cwd))
            sib_keys = extract_keys_from_file(sibling)

            missing_added = [k for k in added_keys if k not in sib_keys]
            lingering_removed = [k for k in removed_keys if k in sib_keys]

            if missing_added or lingering_removed:
                sync_gaps.append(
                    {
                        "source_file": env_file,
                        "target_sibling": sib_rel,
                        "missing_added_keys": missing_added,
                        "lingering_removed_keys": lingering_removed,
                    }
                )

    return {
        "env_files_changed": sorted(changes.keys()),
        "sync_gaps": sync_gaps,
        "value_only_notes": value_only_notes,
        "in_sync": len(sync_gaps) == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify added/removed env config keys are synced across environments.")
    parser.add_argument("--cwd", required=True, help="Local repository directory")
    parser.add_argument("--diff-file", help="Path to unified diff file (reads stdin if omitted)")
    args = parser.parse_args()

    cwd = Path(os.path.expanduser(args.cwd)).resolve()
    try:
        diff_text = Path(args.diff_file).read_text(encoding="utf-8") if args.diff_file else sys.stdin.read()
        result = analyze_env_sync(cwd, diff_text)
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"in_sync": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
