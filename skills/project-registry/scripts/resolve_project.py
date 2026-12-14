#!/usr/bin/env python3
"""Resolve an MR/PR or repository URL against ~/.config/agent-skills/projects.json.

Also manages `scan_roots` so multiple skills can share local code directories
and auto-discover repositories without manual path entry.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_CONFIG_PATH = Path(
    os.environ.get(
        "AGENT_SKILLS_PROJECTS_FILE",
        "~/.config/agent-skills/projects.json",
    )
).expanduser()

SKIP_SCAN_DIRS = {
    "node_modules",
    "vendor",
    "dist",
    "build",
    "target",
    ".venv",
    "venv",
    "__pycache__",
    ".worktrees",
}


def normalize_remote(remote: str) -> str:
    """Normalize HTTPS or SSH git remote URL into 'host/namespace/repo'."""
    remote = remote.strip()
    ssh_match = re.match(r"^(?:[^@]+@)?([^:]+):(.+)$", remote)
    if ssh_match and "://" not in remote:
        host = ssh_match.group(1).lower()
        path = ssh_match.group(2)
    else:
        parsed = urlparse(remote if "://" in remote else f"https://{remote}")
        host = (parsed.hostname or "").lower()
        path = parsed.path

    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    return f"{host}/{path}".lower()


def parse_input_url(url: str) -> dict[str, Any]:
    """Extract platform, host, repo_slug, and optional mr_id from an MR/PR or repo URL."""
    raw = url.strip()
    if "://" not in raw and re.match(r"^(?:[^@]+@)?[^:]+:.+$", raw):
        slug = normalize_remote(raw)
        parts = slug.split("/")
        host = parts[0]
        repo_name = parts[-1]
        namespace = "/".join(parts[1:-1])
        platform = "gitlab" if "gitlab" in host else ("github" if "github" in host else "unknown")
        return {
            "platform": platform,
            "host": host,
            "namespace": namespace,
            "repo_name": repo_name,
            "repo_slug": slug,
            "mr_id": None,
            "https_remote": f"https://{slug}.git",
        }

    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower()
    path = parsed.path.strip("/")

    platform = "unknown"
    mr_id: str | None = None
    repo_path = path

    if "/-/merge_requests/" in f"/{path}":
        platform = "gitlab"
        before_mr, after_mr = path.split("/-/merge_requests/", 1)
        repo_path = before_mr.strip("/")
        mr_id = after_mr.split("/", 1)[0] or None
    elif "/pull/" in f"/{path}":
        platform = "github"
        before_pr, after_pr = path.split("/pull/", 1)
        repo_path = before_pr.strip("/")
        mr_id = after_pr.split("/", 1)[0] or None
    else:
        if "gitlab" in host:
            platform = "gitlab"
        elif "github" in host:
            platform = "github"

    if repo_path.endswith(".git"):
        repo_path = repo_path[:-4]

    parts = [p for p in repo_path.split("/") if p]
    if len(parts) < 2 or not host:
        raise ValueError(f"Cannot extract repository slug from URL: {url}")

    repo_name = parts[-1]
    namespace = "/".join(parts[:-1])
    repo_slug = f"{host}/{repo_path}".lower()

    return {
        "platform": platform,
        "host": host,
        "namespace": namespace,
        "repo_name": repo_name,
        "repo_slug": repo_slug,
        "mr_id": mr_id,
        "https_remote": f"https://{host}/{repo_path}.git",
    }


def load_registry(config_path: Path) -> dict[str, Any]:
    """Load projects registry JSON, returning a default skeleton if missing."""
    try:
        with config_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {"default_root": "~/code", "scan_roots": [], "projects": {}}
    except PermissionError as exc:
        raise PermissionError(
            f"Cannot read {config_path} ({exc}). If running inside a sandbox, retry with sandbox bypassed."
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"Invalid registry format in {config_path}")
    data.setdefault("default_root", "~/code")
    data.setdefault("scan_roots", [])
    data.setdefault("projects", {})
    return data


def save_registry(config_path: Path, data: dict[str, Any]) -> None:
    """Persist projects registry JSON cleanly."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def find_project(registry: dict[str, Any], repo_slug: str) -> tuple[str | None, dict[str, Any] | None]:
    """Find a project entry by canonical slug or normalized remote URL."""
    projects: dict[str, Any] = registry.get("projects", {})
    target = repo_slug.lower()

    for key, entry in projects.items():
        if key.lower() == target:
            return key, entry
        for remote in entry.get("remotes", []):
            if normalize_remote(remote) == target:
                return key, entry
    return None, None


def suggest_clone_path(registry: dict[str, Any], parsed: dict[str, Any]) -> str:
    """Infer a suggested local clone path from existing projects or default_root."""
    projects: dict[str, Any] = registry.get("projects", {})
    target_prefix = f"{parsed['host']}/{parsed['namespace']}".lower()
    repo_name = parsed["repo_name"]

    best_parent: str | None = None
    best_score = -1

    for key, entry in projects.items():
        local_path = entry.get("local_path")
        if not local_path:
            continue
        key_parts = key.lower().split("/")
        key_ns = "/".join(key_parts[:-1])
        if key_ns == target_prefix:
            best_parent = str(Path(os.path.expanduser(local_path)).parent)
            break
        if key_parts[0] == parsed["host"] and best_score < 1:
            best_parent = str(Path(os.path.expanduser(local_path)).parent)
            best_score = 1

    if best_parent:
        return str(Path(best_parent) / repo_name)

    scan_roots = registry.get("scan_roots", [])
    base_root = scan_roots[0] if scan_roots else registry.get("default_root", "~/code")
    default_root = Path(os.path.expanduser(base_root))
    return str(default_root / parsed["host"] / parsed["namespace"] / repo_name)


def run_git(repo_path: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a git command against a repository directory."""
    return subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def list_repo_remotes(repo_path: Path) -> list[str]:
    """Return deduplicated remote URLs for a local git repository."""
    res = run_git(repo_path, ["remote", "-v"])
    if res.returncode != 0:
        return []
    remotes: list[str] = []
    seen: set[str] = set()
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] not in seen:
            seen.add(parts[1])
            remotes.append(parts[1])
    return remotes


def detect_languages(repo_path: Path) -> list[str]:
    """Detect primary programming languages in a local repository from marker files."""
    langs: list[str] = []
    if (repo_path / "go.mod").exists():
        langs.append("go")
    if (repo_path / "pubspec.yaml").exists():
        langs.append("dart")
    if (repo_path / "pyproject.toml").exists() or (repo_path / "requirements.txt").exists() or (repo_path / "setup.py").exists():
        langs.append("python")
    if (repo_path / "Package.swift").exists() or any(repo_path.glob("*.xcodeproj")) or any(repo_path.glob("*.xcworkspace")):
        langs.append("swift")
    if (repo_path / "tsconfig.json").exists():
        langs.append("typescript")
    elif (repo_path / "package.json").exists():
        langs.append("javascript")
    if (repo_path / "pom.xml").exists():
        langs.append("java")
    if (repo_path / "build.gradle.kts").exists() or (repo_path / "settings.gradle.kts").exists():
        if any(repo_path.rglob("*.kt")):
            langs.append("kotlin")
        if any(repo_path.rglob("*.java")) and "java" not in langs:
            langs.append("java")
        if "kotlin" not in langs and "java" not in langs:
            langs.append("kotlin")
    elif (repo_path / "build.gradle").exists():
        if any(repo_path.rglob("*.kt")):
            langs.append("kotlin")
        if "java" not in langs:
            langs.append("java")
    return langs


def walk_git_repos(scan_root: Path, max_depth: int = 5) -> list[tuple[Path, list[str]]]:
    """Walk scan_root and collect (repo_path, remotes) for all git repos found."""
    root = scan_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Scan root does not exist: {root}")

    discovered: list[tuple[Path, list[str]]] = []
    root_depth = len(root.parts)

    for current, dirs, _files in os.walk(root):
        cur_path = Path(current)
        depth = len(cur_path.parts) - root_depth

        if (cur_path / ".git").exists():
            remotes = list_repo_remotes(cur_path)
            if remotes:
                discovered.append((cur_path, remotes))
            dirs[:] = []
            continue

        if depth >= max_depth:
            dirs[:] = []
            continue

        dirs[:] = [
            d for d in dirs
            if not d.startswith(".") and d not in SKIP_SCAN_DIRS
        ]

    return discovered


def scan_for_repo(
    scan_root: Path,
    target_slug: str,
    max_depth: int = 5,
) -> tuple[Path | None, list[str]]:
    """Scan a root folder for a git repository matching target_slug."""
    target = target_slug.lower()
    for repo_path, remotes in walk_git_repos(scan_root, max_depth=max_depth):
        if any(normalize_remote(r) == target for r in remotes):
            return repo_path, remotes
    return None, []


def add_scan_root(
    config_path: Path,
    registry: dict[str, Any],
    folder: str,
    index_repos: bool = False,
) -> dict[str, Any]:
    """Add a folder to scan_roots in projects.json and optionally index all repos inside it."""
    resolved = str(Path(os.path.expanduser(folder)).resolve())
    if not Path(resolved).is_dir():
        raise FileNotFoundError(f"Folder does not exist: {resolved}")

    scan_roots: list[str] = registry.setdefault("scan_roots", [])
    normalized_existing = {str(Path(os.path.expanduser(p)).resolve()) for p in scan_roots}
    added = False
    if resolved not in normalized_existing:
        scan_roots.append(resolved)
        added = True

    indexed_keys: list[str] = []
    if index_repos:
        for repo_path, remotes in walk_git_repos(Path(resolved)):
            key = normalize_remote(remotes[0])
            existing = registry["projects"].get(key, {})
            entry = {
                "local_path": str(repo_path),
                "remotes": remotes,
                "default_base_branch": existing.get("default_base_branch", "main"),
                "languages": existing.get("languages") or detect_languages(repo_path),
            }
            if "worktree_root" in existing:
                entry["worktree_root"] = existing["worktree_root"]
            registry["projects"][key] = entry
            indexed_keys.append(key)

    save_registry(config_path, registry)
    return {
        "status": "updated",
        "config_path": str(config_path),
        "added_scan_root": resolved if added else None,
        "scan_roots": scan_roots,
        "indexed_count": len(indexed_keys),
        "indexed_projects": indexed_keys,
    }


def remove_scan_root(config_path: Path, registry: dict[str, Any], folder: str) -> dict[str, Any]:
    """Remove a folder from scan_roots in projects.json."""
    target = str(Path(os.path.expanduser(folder)).resolve())
    before = registry.get("scan_roots", [])
    after = [p for p in before if str(Path(os.path.expanduser(p)).resolve()) != target]
    registry["scan_roots"] = after
    save_registry(config_path, registry)
    return {
        "status": "updated",
        "config_path": str(config_path),
        "removed": len(before) - len(after),
        "scan_roots": after,
    }


def find_existing_worktree(repo_path: Path, branch: str) -> str | None:
    """Return existing worktree path if branch is already checked out in a worktree."""
    res = run_git(repo_path, ["worktree", "list", "--porcelain"])
    if res.returncode != 0:
        return None
    current_wt: str | None = None
    target_ref = f"refs/heads/{branch}"
    for line in res.stdout.splitlines():
        if line.startswith("worktree "):
            current_wt = line.split(" ", 1)[1].strip()
        elif line.startswith("branch ") and current_wt:
            if line.split(" ", 1)[1].strip() == target_ref:
                return current_wt
    return None


def ensure_worktree(
    local_path: Path,
    entry: dict[str, Any],
    parsed: dict[str, Any],
    branch: str,
    base_branch: str | None,
) -> dict[str, Any]:
    """Fetch origin and create (or reuse) a git worktree for the target branch."""
    fetch_res = run_git(local_path, ["fetch", "origin"])
    if fetch_res.returncode != 0:
        return {"worktree_error": fetch_res.stderr.strip() or "git fetch failed"}

    existing = find_existing_worktree(local_path, branch)
    if existing:
        return {"worktree_path": existing, "worktree_reused": True}

    safe_branch = re.sub(r"[^a-zA-Z0-9._-]+", "-", branch).strip("-")
    worktree_root_cfg = entry.get("worktree_root")
    if worktree_root_cfg:
        wt_root = Path(os.path.expanduser(worktree_root_cfg))
    else:
        wt_root = local_path.parent / ".worktrees" / parsed["repo_name"]
    wt_path = wt_root / safe_branch
    wt_path.parent.mkdir(parents=True, exist_ok=True)

    local_branch_exists = run_git(local_path, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"]).returncode == 0
    remote_branch_exists = run_git(local_path, ["show-ref", "--verify", "--quiet", f"refs/remotes/origin/{branch}"]).returncode == 0

    if local_branch_exists:
        cmd = ["worktree", "add", str(wt_path), branch]
    elif remote_branch_exists:
        cmd = ["worktree", "add", "--track", "-b", branch, str(wt_path), f"origin/{branch}"]
    elif parsed.get("mr_id") and parsed.get("platform") in ("gitlab", "github"):
        mr_id = parsed["mr_id"]
        remote_ref = f"refs/merge-requests/{mr_id}/head" if parsed["platform"] == "gitlab" else f"refs/pull/{mr_id}/head"
        fetch_mr = run_git(local_path, ["fetch", "origin", f"{remote_ref}:refs/heads/{branch}"])
        if fetch_mr.returncode == 0:
            cmd = ["worktree", "add", str(wt_path), branch]
        else:
            base = base_branch or entry.get("default_base_branch") or "main"
            cmd = ["worktree", "add", "-b", branch, str(wt_path), f"origin/{base}"]
    else:
        base = base_branch or entry.get("default_base_branch") or "main"
        cmd = ["worktree", "add", "-b", branch, str(wt_path), f"origin/{base}"]

    add_res = run_git(local_path, cmd)
    if add_res.returncode != 0:
        return {"worktree_error": add_res.stderr.strip() or add_res.stdout.strip()}

    return {"worktree_path": str(wt_path), "worktree_reused": False}


def remove_worktree(
    local_path: Path,
    target: str,
    delete_branch: bool = False,
) -> dict[str, Any]:
    """Remove a git worktree (by path or branch name) and optionally delete its local branch."""
    target_path = Path(os.path.expanduser(target))
    branch_name: str | None = None
    wt_path: Path | None = None

    res = run_git(local_path, ["worktree", "list", "--porcelain"])
    if res.returncode == 0:
        cur_wt: str | None = None
        cur_branch: str | None = None
        for line in res.stdout.splitlines():
            if line.startswith("worktree "):
                cur_wt = line.split(" ", 1)[1].strip()
                cur_branch = None
            elif line.startswith("branch "):
                cur_branch = line.split(" ", 1)[1].strip().removeprefix("refs/heads/")
            elif line.strip() == "" and cur_wt:
                if Path(cur_wt).resolve() == target_path.resolve() or cur_branch == target:
                    wt_path = Path(cur_wt)
                    branch_name = cur_branch
                    break
                cur_wt = None
        if not wt_path and cur_wt:
            if Path(cur_wt).resolve() == target_path.resolve() or cur_branch == target:
                wt_path = Path(cur_wt)
                branch_name = cur_branch

    if not wt_path:
        wt_path = target_path

    if wt_path.resolve() == local_path.resolve():
        raise ValueError("Refusing to remove the main repository working tree")

    if wt_path.exists():
        rm_res = run_git(local_path, ["worktree", "remove", "--force", str(wt_path)])
        if rm_res.returncode != 0:
            raise RuntimeError(rm_res.stderr.strip() or rm_res.stdout.strip() or "git worktree remove failed")

    run_git(local_path, ["worktree", "prune"])

    branch_deleted = False
    if delete_branch and branch_name:
        del_res = run_git(local_path, ["branch", "-D", branch_name])
        branch_deleted = del_res.returncode == 0

    return {
        "status": "worktree_removed",
        "removed_worktree": str(wt_path),
        "branch_deleted": branch_name if branch_deleted else None,
    }


def register_project(
    config_path: Path,
    registry: dict[str, Any],
    parsed: dict[str, Any],
    local_path_str: str,
    base_branch: str | None,
) -> dict[str, Any]:
    """Register or update a local repository in the shared projects.json file."""
    local_path = Path(os.path.expanduser(local_path_str)).resolve()
    if not local_path.is_dir():
        raise FileNotFoundError(f"Local path does not exist: {local_path}")

    remotes = list_repo_remotes(local_path) or [parsed["https_remote"]]
    key = parsed["repo_slug"]
    existing = registry["projects"].get(key, {})
    languages = existing.get("languages") or detect_languages(local_path)
    entry = {
        "local_path": str(local_path),
        "remotes": remotes,
        "default_base_branch": base_branch or existing.get("default_base_branch", "main"),
        "languages": languages,
    }
    if "worktree_root" in existing:
        entry["worktree_root"] = existing["worktree_root"]

    registry["projects"][key] = entry
    save_registry(config_path, registry)
    return {"status": "registered", "config_path": str(config_path), "project_key": key, "entry": entry}


SUBCOMMANDS = {
    "list",
    "add-root",
    "remove-root",
    "register",
    "resolve",
    "worktree-add",
    "worktree-remove",
    "fetch-mr",
}


def _build_legacy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Resolve MR/PR URL and manage shared project registry.")
    parser.add_argument("--url", help="MR/PR URL or git repository URL")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")
    parser.add_argument("--worktree", help="Branch name to create/reuse a git worktree for")
    parser.add_argument("--remove-worktree", help="Worktree path or branch name to remove")
    parser.add_argument("--delete-branch", action="store_true", help="With --remove-worktree, also delete the local branch")
    parser.add_argument("--base", help="Base branch when creating a new worktree branch")
    parser.add_argument("--scan-root", help="Code root folder to scan (and save to scan_roots if found)")
    parser.add_argument("--register", help="Register an existing local clone path into projects.json")
    parser.add_argument("--add-scan-root", help="Add a folder to scan_roots in projects.json")
    parser.add_argument("--remove-scan-root", help="Remove a folder from scan_roots in projects.json")
    parser.add_argument("--index", action="store_true", help="With --add-scan-root, index all git repos found")
    parser.add_argument("--list-registry", action="store_true", help="Print scan_roots and registered projects")
    return parser


def _parse_subcommand_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="project-registry", description="Manage project registry, worktrees, and MR context.")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_list = sub.add_parser("list", help="Print scan_roots and registered projects")
    p_list.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    p_add = sub.add_parser("add-root", help="Add a folder to scan_roots")
    p_add.add_argument("--path", required=True, help="Folder path to add")
    p_add.add_argument("--index", action="store_true", help="Index all git repos found")
    p_add.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    p_rm = sub.add_parser("remove-root", help="Remove a folder from scan_roots")
    p_rm.add_argument("--path", required=True, help="Folder path to remove")
    p_rm.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    p_reg = sub.add_parser("register", help="Register an existing local clone path")
    p_reg.add_argument("--url", required=True, help="MR/PR URL or git repository URL")
    p_reg.add_argument("--path", required=True, help="Local repository path")
    p_reg.add_argument("--base", help="Default base branch")
    p_reg.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    p_res = sub.add_parser("resolve", help="Resolve MR/PR or repository URL to local repo")
    p_res.add_argument("--url", required=True, help="MR/PR URL or git repository URL")
    p_res.add_argument("--scan-root", help="Code root folder to scan if not registered")
    p_res.add_argument("--base", help="Default base branch")
    p_res.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    p_wt_add = sub.add_parser("worktree-add", help="Create or reuse an isolated git worktree")
    p_wt_add.add_argument("--url", required=True, help="MR/PR URL or git repository URL")
    p_wt_add.add_argument("--branch", required=True, help="Branch name for the worktree")
    p_wt_add.add_argument("--base", help="Base branch when creating a new worktree branch")
    p_wt_add.add_argument("--scan-root", help="Code root folder to scan if not registered")
    p_wt_add.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    p_wt_rm = sub.add_parser("worktree-remove", help="Remove a git worktree")
    p_wt_rm.add_argument("--url", required=True, help="MR/PR URL or git repository URL")
    p_wt_rm.add_argument("--target", required=True, help="Worktree path or branch name to remove")
    p_wt_rm.add_argument("--delete-branch", action="store_true", help="Also delete the local branch")
    p_wt_rm.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")

    parsed = parser.parse_args(argv)
    # Normalize into the same namespace attributes used by main()
    return argparse.Namespace(
        config=parsed.config,
        list_registry=(parsed.subcommand == "list"),
        add_scan_root=parsed.path if parsed.subcommand == "add-root" else None,
        index=getattr(parsed, "index", False),
        remove_scan_root=parsed.path if parsed.subcommand == "remove-root" else None,
        url=getattr(parsed, "url", None),
        register=parsed.path if parsed.subcommand == "register" else None,
        scan_root=getattr(parsed, "scan_root", None),
        base=getattr(parsed, "base", None),
        worktree=parsed.branch if parsed.subcommand == "worktree-add" else None,
        remove_worktree=parsed.target if parsed.subcommand == "worktree-remove" else None,
        delete_branch=getattr(parsed, "delete_branch", False),
    )


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "fetch-mr":
        fetch_script = Path(__file__).resolve().parent / "fetch_mr_context.py"
        return subprocess.run([sys.executable, str(fetch_script), *argv[1:]], check=False).returncode

    if not argv or argv[0] in SUBCOMMANDS or argv[0] in ("-h", "--help"):
        args = _parse_subcommand_args(argv)
    else:
        parser = _build_legacy_parser()
        args = parser.parse_args(argv)

    config_path = Path(os.path.expanduser(args.config))
    try:
        registry = load_registry(config_path)

        if args.list_registry:
            print(
                json.dumps(
                    {
                        "config_path": str(config_path),
                        "default_root": registry.get("default_root"),
                        "scan_roots": registry.get("scan_roots", []),
                        "project_count": len(registry.get("projects", {})),
                        "projects": list(registry.get("projects", {}).keys()),
                    },
                    indent=2,
                )
            )
            return 0

        if args.add_scan_root:
            print(json.dumps(add_scan_root(config_path, registry, args.add_scan_root, args.index), indent=2))
            return 0

        if args.remove_scan_root:
            print(json.dumps(remove_scan_root(config_path, registry, args.remove_scan_root), indent=2))
            return 0

        if not args.url:
            parser.error("--url is required unless using --list-registry, --add-scan-root, or --remove-scan-root")

        parsed = parse_input_url(args.url)

        if args.register:
            out = register_project(config_path, registry, parsed, args.register, args.base)
            print(json.dumps(out, indent=2))
            return 0

        key, entry = find_project(registry, parsed["repo_slug"])
        if entry and entry.get("local_path"):
            local_path = Path(os.path.expanduser(entry["local_path"]))
            if local_path.is_dir():
                if not entry.get("languages"):
                    detected = detect_languages(local_path)
                    if detected:
                        entry["languages"] = detected
                        save_registry(config_path, registry)
                result: dict[str, Any] = {
                    "status": "found",
                    "config_path": str(config_path),
                    "project_key": key,
                    "local_path": str(local_path),
                    "platform": parsed["platform"],
                    "mr_id": parsed["mr_id"],
                    "default_base_branch": entry.get("default_base_branch", "main"),
                    "languages": entry.get("languages", []),
                }
                if args.remove_worktree:
                    print(json.dumps(remove_worktree(local_path, args.remove_worktree, args.delete_branch), indent=2))
                    return 0
                if args.worktree:
                    result.update(ensure_worktree(local_path, entry, parsed, args.worktree, args.base))
                print(json.dumps(result, indent=2))
                return 0

        roots_to_scan: list[str] = []
        if args.scan_root:
            roots_to_scan.append(args.scan_root)
        for saved_root in registry.get("scan_roots", []):
            if saved_root not in roots_to_scan:
                roots_to_scan.append(saved_root)

        scanned_roots: list[str] = []
        for root_str in roots_to_scan:
            root_path = Path(os.path.expanduser(root_str))
            if not root_path.is_dir():
                continue
            scanned_roots.append(str(root_path.resolve()))
            found_path, found_remotes = scan_for_repo(root_path, parsed["repo_slug"])
            if found_path:
                if args.scan_root:
                    add_scan_root(config_path, registry, args.scan_root, index_repos=False)
                reg_info = register_project(config_path, registry, parsed, str(found_path), args.base)
                entry = reg_info["entry"]
                result = {
                    "status": "found",
                    "discovered_via_scan": True,
                    "scanned_roots": scanned_roots,
                    "config_path": str(config_path),
                    "project_key": reg_info["project_key"],
                    "local_path": str(found_path),
                    "remotes": found_remotes,
                    "platform": parsed["platform"],
                    "mr_id": parsed["mr_id"],
                    "default_base_branch": entry.get("default_base_branch", "main"),
                }
                if args.worktree:
                    result.update(ensure_worktree(found_path, entry, parsed, args.worktree, args.base))
                print(json.dumps(result, indent=2))
                return 0

        suggested_path = suggest_clone_path(registry, parsed)
        result = {
            "status": "not_found",
            "config_path": str(config_path),
            "repo_slug": parsed["repo_slug"],
            "platform": parsed["platform"],
            "mr_id": parsed["mr_id"],
            "https_remote": parsed["https_remote"],
            "scanned_roots": scanned_roots,
            "suggested_clone_path": suggested_path,
            "clone_command": f"git clone {parsed['https_remote']} {suggested_path}",
        }
        print(json.dumps(result, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
