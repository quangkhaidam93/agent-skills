#!/usr/bin/env python3
"""Fetch MR/PR metadata and filtered diff (excluding noisy lockfiles/generated files).

Validates that the MR/PR title contains an issue identifier or link before
fetching the diff. Supports GitLab (`glab`), GitHub (`gh`), or local git fallback.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

NOISE_PATTERNS = (
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.lock",
    "Gemfile.lock",
    "poetry.lock",
    "composer.lock",
    "go.sum",
    "*.pb.go",
    "*.min.js",
    "*.min.css",
    "*.map",
)

ISSUE_URL_RE = re.compile(r"https?://\S+/(?:browse|issues)/\S+")
JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")
HASH_ISSUE_RE = re.compile(r"(?:^|[\s(\[])(#\d+)\b")


CLI_INSTALL_HINTS = {
    "glab": "brew install glab && glab auth login",
    "gh": "brew install gh && gh auth login",
    "git": "brew install git",
}


def run_cmd(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run a CLI command and capture output (fail-fast with install hint if missing)."""
    exe = cmd[0]
    if not shutil.which(exe):
        hint = CLI_INSTALL_HINTS.get(exe, f"Install `{exe}` and ensure it is in PATH")
        raise RuntimeError(f"MISSING_TOOL: `{exe}` is not installed. Install with: {hint}")
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)


def extract_title_from_view(platform: str, view_output: str) -> str:
    """Extract MR/PR title from `glab mr view` or `gh pr view --json` output."""
    stripped = view_output.strip()
    if stripped.startswith("{"):
        data = json.loads(stripped)
        return str(data.get("title", "")).strip()

    for line in stripped.splitlines():
        if line.lower().startswith("title:"):
            return line.split(":", 1)[1].strip()
    return ""


def extract_issue_from_title(title: str, issue_base_url: str | None = None) -> dict[str, str] | None:
    """Extract an issue ID or link from an MR/PR title without fetching issue details."""
    if not title:
        return None

    url_match = ISSUE_URL_RE.search(title)
    if url_match:
        url = url_match.group(0).rstrip(").,]>")
        return {"issue_id": url.rsplit("/", 1)[-1], "issue_link": url}

    jira_match = JIRA_KEY_RE.search(title)
    if jira_match:
        key = jira_match.group(1)
        if issue_base_url:
            base = issue_base_url.rstrip("/")
            return {"issue_id": key, "issue_link": f"[{key}]({base}/{key})"}
        return {"issue_id": key, "issue_link": key}

    hash_match = HASH_ISSUE_RE.search(title)
    if hash_match:
        key = hash_match.group(1)
        return {"issue_id": key, "issue_link": key}

    return None


def is_noise_file(file_path: str) -> bool:
    """Check whether a changed file matches noisy lock/generated patterns."""
    name = Path(file_path).name
    return any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(file_path, pat) for pat in NOISE_PATTERNS)


def filter_unified_diff(diff_text: str, max_lines: int) -> tuple[str, list[str]]:
    """Strip noisy file hunks from unified diff and truncate if needed."""
    kept_lines: list[str] = []
    skipped_files: list[str] = []
    skip_current = False

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            b_path = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else ""
            if b_path and is_noise_file(b_path):
                skip_current = True
                skipped_files.append(b_path)
                continue
            skip_current = False
        if not skip_current:
            kept_lines.append(line)

    truncated = False
    if max_lines > 0 and len(kept_lines) > max_lines:
        kept_lines = kept_lines[:max_lines]
        truncated = True

    output = "\n".join(kept_lines)
    if truncated:
        output += f"\n\n... [diff truncated at {max_lines} lines; inspect specific files for more] ..."
    return output, skipped_files


def fetch_with_cli(
    platform: str,
    target: str | None,
    cwd: str | None,
    issue_base_url: str | None,
    allow_missing_issue: bool,
) -> tuple[str, str, dict[str, str] | None]:
    """Fetch metadata, validate issue in title, then fetch diff using glab or gh."""
    if platform == "gitlab":
        view_cmd = ["glab", "mr", "view"] + ([target] if target else [])
        diff_cmd = ["glab", "mr", "diff"] + ([target] if target else [])
    elif platform == "github":
        view_cmd = ["gh", "pr", "view"] + ([target] if target else []) + [
            "--json",
            "title,url,baseRefName,headRefName,body",
        ]
        diff_cmd = ["gh", "pr", "diff"] + ([target] if target else [])
    else:
        raise ValueError(f"Unsupported platform for CLI fetch: {platform}")

    view_res = run_cmd(view_cmd, cwd=cwd)
    if view_res.returncode != 0:
        raise RuntimeError(view_res.stderr.strip() or view_res.stdout.strip() or f"{view_cmd[0]} failed")

    title = extract_title_from_view(platform, view_res.stdout)
    issue_info = extract_issue_from_title(title, issue_base_url)
    if not issue_info and not allow_missing_issue:
        raise LookupError(
            f'MISSING_ISSUE_IN_TITLE: MR/PR title "{title}" does not contain an issue ID or link.'
        )

    diff_res = run_cmd(diff_cmd, cwd=cwd)
    if diff_res.returncode != 0:
        raise RuntimeError(diff_res.stderr.strip() or diff_res.stdout.strip() or f"{diff_cmd[0]} diff failed")

    return view_res.stdout.strip(), diff_res.stdout, issue_info


def fetch_local_git(base_branch: str, cwd: str | None) -> tuple[str, str]:
    """Fallback to local git log and diff against base branch."""
    log_res = run_cmd(["git", "log", "-n", "20", "--oneline", f"origin/{base_branch}..HEAD"], cwd=cwd)
    stat_res = run_cmd(["git", "diff", "--stat", f"origin/{base_branch}...HEAD"], cwd=cwd)
    diff_res = run_cmd(["git", "diff", f"origin/{base_branch}...HEAD"], cwd=cwd)

    if diff_res.returncode != 0:
        raise RuntimeError(diff_res.stderr.strip() or "git diff failed")

    meta = f"## Commits\n{log_res.stdout.strip()}\n\n## Diff Stat\n{stat_res.stdout.strip()}"
    return meta, diff_res.stdout


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch MR/PR metadata and filtered diff.")
    parser.add_argument("--platform", choices=["gitlab", "github", "git"], required=True)
    parser.add_argument("--target", help="MR/PR ID or URL (optional for current branch)")
    parser.add_argument("--cwd", help="Local repository or worktree directory")
    parser.add_argument("--base", default="main", help="Base branch for local git fallback")
    parser.add_argument("--issue-base-url", help="Base URL to format issue links (e.g. https://jira.example.com/browse/)")
    parser.add_argument("--allow-missing-issue", action="store_true", help="Do not fail if MR/PR title has no issue")
    parser.add_argument("--max-diff-lines", type=int, default=600, help="Max diff lines to print (0 = unlimited)")
    args = parser.parse_args()

    try:
        issue_info: dict[str, str] | None = None
        if args.platform == "git":
            meta, raw_diff = fetch_local_git(args.base, args.cwd)
        else:
            meta, raw_diff, issue_info = fetch_with_cli(
                args.platform,
                args.target,
                args.cwd,
                args.issue_base_url,
                args.allow_missing_issue,
            )

        clean_diff, skipped = filter_unified_diff(raw_diff, args.max_diff_lines)
        if issue_info:
            print("=== ISSUE ===")
            print(issue_info["issue_link"])
            print()
        print("=== MR/PR METADATA ===")
        print(meta)
        if skipped:
            print("\n=== SKIPPED NOISE FILES ===")
            for f in skipped:
                print(f"- {f}")
        print("\n=== FILTERED DIFF ===")
        print(clean_diff)
        return 0
    except LookupError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
