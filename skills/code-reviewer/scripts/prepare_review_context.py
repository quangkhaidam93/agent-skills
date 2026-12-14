#!/usr/bin/env python3
"""Prepare a clean, token-efficient code review context in a single call.

Supports 3 modes:
1. MR/PR URL (--url): resolves local repo via project-registry and fetches MR/PR diff.
2. Commit (--commit <hash|HEAD>): diffs only that commit.
3. Default: diffs current branch against origin/master or origin/main.

Automatically filters out generated files and lockfiles.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

GENERATED_PATTERNS = (
    "*.pb.go",
    "*_grpc.pb.go",
    "*.pb.gw.go",
    "*_mock.go",
    "mock_*.go",
    "*.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "go.sum",
    "*.min.js",
    "*.min.css",
    "*.map",
    "*.generated.*",
)

GENERATED_DIR_PREFIXES = ("dist/", "build/", "vendor/", ".next/")


CLI_INSTALL_HINTS = {
    "glab": "brew install glab && glab auth login",
    "gh": "brew install gh && gh auth login",
    "git": "brew install git",
}


def run_cmd(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run a CLI command and capture output (fail-fast with install hint if missing)."""
    exe = cmd[0]
    if exe not in (sys.executable, "python3") and not shutil.which(exe):
        hint = CLI_INSTALL_HINTS.get(exe, f"Install `{exe}` and ensure it is in PATH")
        raise RuntimeError(f"MISSING_TOOL: `{exe}` is not installed. Install with: {hint}")
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, check=False)


def is_generated_file(path_str: str) -> bool:
    """Return True if path matches generated code, lockfiles, or build artifacts."""
    norm = path_str.strip().lstrip("./")
    name = Path(norm).name
    if any(norm.startswith(prefix) for prefix in GENERATED_DIR_PREFIXES):
        return True
    return any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(norm, pat) for pat in GENERATED_PATTERNS)


def detect_default_base(cwd: Path) -> str:
    """Detect whether the repository uses origin/master, origin/main, master, or main."""
    for ref, name in (
        ("refs/remotes/origin/master", "master"),
        ("refs/remotes/origin/main", "main"),
        ("refs/heads/master", "master"),
        ("refs/heads/main", "main"),
    ):
        if run_cmd(["git", "show-ref", "--verify", "--quiet", ref], cwd).returncode == 0:
            return name
    return "main"


def resolve_via_registry(url: str, worktree_branch: str | None = None) -> dict[str, Any]:
    """Call sibling project-registry/scripts/resolve_project.py to locate the repo (and optionally create a worktree)."""
    resolver = Path(__file__).resolve().parents[2] / "project-registry" / "scripts" / "resolve_project.py"
    cmd = [sys.executable, str(resolver), "--url", url]
    if worktree_branch:
        cmd.extend(["--worktree", worktree_branch])
    res = run_cmd(cmd)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "resolve_project.py failed")
    return json.loads(res.stdout)


def split_files(files: list[str]) -> tuple[list[str], list[str]]:
    """Split changed file paths into (review_files, skipped_generated_files)."""
    review_files: list[str] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for f in files:
        f = f.strip()
        if not f or f in seen:
            continue
        seen.add(f)
        if is_generated_file(f):
            skipped.append(f)
        else:
            review_files.append(f)
    return review_files, skipped


def filter_diff(diff_text: str, max_lines: int) -> str:
    """Drop generated-file hunks from unified diff and truncate at max_lines."""
    kept: list[str] = []
    skip = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            b_path = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else ""
            skip = bool(b_path and is_generated_file(b_path))
        if not skip:
            kept.append(line)

    if max_lines > 0 and len(kept) > max_lines:
        kept = kept[:max_lines] + [f"\n... [diff truncated at {max_lines} lines] ..."]
    return "\n".join(kept)


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare clean code-review scope, files, and diff.")
    parser.add_argument("--url", help="MR/PR URL to review")
    parser.add_argument("--commit", help="Commit hash or HEAD to review")
    parser.add_argument("--cwd", default=".", help="Local repository directory (optional when --url is provided)")
    parser.add_argument("--base", help="Override base branch (default: auto-detect master/main)")
    parser.add_argument("--max-diff-lines", type=int, default=800, help="Max diff lines (0 = unlimited)")
    args = parser.parse_args()

    try:
        if args.url:
            resolved = resolve_via_registry(args.url)
            if resolved.get("status") != "found":
                print(json.dumps({"status": "repo_not_found", "registry_result": resolved}, indent=2))
                return 2
            platform = resolved["platform"]
            mr_id = resolved.get("mr_id")
            if mr_id:
                prefix = "mr" if platform == "gitlab" else "pr"
                wt_resolved = resolve_via_registry(args.url, worktree_branch=f"{prefix}-{mr_id}")
                if wt_resolved.get("worktree_error"):
                    raise RuntimeError(f"Worktree setup failed: {wt_resolved['worktree_error']}")
                cwd = Path(wt_resolved["worktree_path"]).resolve()
            else:
                cwd = Path(resolved["local_path"]).resolve()
            base_branch = args.base or resolved.get("default_base_branch") or detect_default_base(cwd)

            if platform == "gitlab":
                diff_res = run_cmd(["glab", "mr", "diff", args.url], cwd)
            elif platform == "github":
                diff_res = run_cmd(["gh", "pr", "diff", args.url], cwd)
            else:
                raise ValueError(f"Unsupported platform for URL review: {platform}")
            if diff_res.returncode != 0:
                raise RuntimeError(diff_res.stderr.strip() or diff_res.stdout.strip() or "CLI diff failed")

            raw_files = re.findall(r"^diff --git a/.+? b/(.+)$", diff_res.stdout, flags=re.MULTILINE)
            review_files, skipped = split_files(raw_files)
            scope = f"MR/PR {args.url}"
            raw_diff = diff_res.stdout
            target = args.url

        elif args.commit:
            cwd = Path(os.path.expanduser(args.cwd)).resolve()
            platform = "git"
            base_branch = args.base or detect_default_base(cwd)
            target = args.commit
            files_res = run_cmd(["git", "diff-tree", "--no-commit-id", "--name-only", "-r", args.commit], cwd)
            if files_res.returncode != 0:
                raise RuntimeError(files_res.stderr.strip() or f"Invalid commit: {args.commit}")
            review_files, skipped = split_files(files_res.stdout.splitlines())
            show_cmd = ["git", "show", "--format=medium", args.commit]
            if review_files:
                show_cmd.extend(["--", *review_files])
            diff_res = run_cmd(show_cmd, cwd)
            raw_diff = diff_res.stdout if review_files else ""
            scope = f"Commit {args.commit}"

        else:
            cwd = Path(os.path.expanduser(args.cwd)).resolve()
            platform = "git"
            base_branch = args.base or detect_default_base(cwd)
            target = None
            base_ref = f"origin/{base_branch}" if run_cmd(["git", "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{base_branch}"], cwd).returncode == 0 else base_branch
            files_res = run_cmd(["git", "diff", "--name-only", f"{base_ref}...HEAD"], cwd)
            if files_res.returncode != 0:
                raise RuntimeError(files_res.stderr.strip() or f"Failed to diff against {base_ref}")
            review_files, skipped = split_files(files_res.stdout.splitlines())
            diff_cmd = ["git", "diff", f"{base_ref}...HEAD"]
            if review_files:
                diff_cmd.extend(["--", *review_files])
            diff_res = run_cmd(diff_cmd, cwd)
            raw_diff = diff_res.stdout if review_files else ""
            scope = f"HEAD vs {base_ref}"

        full_diff = filter_diff(raw_diff, 0)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix="code_review_",
            suffix=".patch",
            dir="/tmp",
            delete=False,
        ) as tf:
            tf.write(full_diff)
            diff_file_path = tf.name

        diff_preview = filter_diff(raw_diff, args.max_diff_lines)
        diff_truncated = args.max_diff_lines > 0 and len(full_diff.splitlines()) > args.max_diff_lines

        print(
            json.dumps(
                {
                    "status": "ready",
                    "scope": scope,
                    "cwd": str(cwd),
                    "platform": platform,
                    "target": target,
                    "base_branch": base_branch,
                    "review_files": review_files,
                    "skipped_generated_files": skipped,
                    "diff_file": diff_file_path,
                    "diff_truncated": diff_truncated,
                    "diff": diff_preview,
                },
                indent=2,
            )
        )
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
