#!/usr/bin/env python3
"""Run local linters, complexity/duplicate checks, and test coverage (Go & Java only)
strictly on the changed files of an MR/PR or git branch.

Reads/updates `languages` in ~/.config/agent-skills/projects.json automatically.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(
    os.environ.get(
        "AGENT_SKILLS_PROJECTS_FILE",
        "~/.config/agent-skills/projects.json",
    )
).expanduser()

LANG_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "go": (".go",),
    "java": (".java",),
    "kotlin": (".kt", ".kts"),
    "dart": (".dart",),
    "python": (".py",),
    "swift": (".swift",),
    "javascript": (".js", ".jsx", ".mjs", ".cjs"),
    "typescript": (".ts", ".tsx", ".mts", ".cts"),
}

TOOL_INSTALL_HINTS: dict[str, str] = {
    "git": "brew install git",
    "glab": "brew install glab && glab auth login",
    "gh": "brew install gh && gh auth login",
    "go": "brew install go",
    "golangci-lint": "brew install golangci-lint",
    "gocognit": "go install github.com/uudashr/gocognit/cmd/gocognit@latest",
    "dupl": "go install github.com/mibk/dupl@latest",
    "lizard": "pipx install lizard  # or: pip install lizard",
    "jscpd": "npm install -g jscpd",
    "ruff": "brew install ruff  # or: pipx install ruff",
    "flake8": "pipx install flake8",
    "radon": "pipx install radon",
    "swiftlint": "brew install swiftlint",
    "ktlint": "brew install ktlint",
    "eslint": "npm install -D eslint",
    "tsc": "npm install -D typescript",
    "dart": "brew install dart-sdk",
    "mvn": "brew install maven",
    "semgrep": "brew install semgrep  # or: pipx install semgrep",
    "gitleaks": "brew install gitleaks",
    "gosec": "go install github.com/securego/gosec/v2/cmd/gosec@latest",
    "bandit": "pipx install bandit",
}


def run_cmd(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    """Execute a command in cwd and capture stdout/stderr."""
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)


def detect_languages(repo_path: Path) -> list[str]:
    """Detect project languages from standard build/config marker files."""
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


def resolve_or_update_languages(config_path: Path, cwd: Path, url: str | None) -> list[str]:
    """Look up languages in projects.json; auto-detect and persist if missing."""
    resolved_cwd = cwd.resolve()
    registry: dict[str, Any] = {}
    matched_key: str | None = None

    try:
        with config_path.open("r", encoding="utf-8") as fh:
            registry = json.load(fh)
    except FileNotFoundError:
        registry = {}
    except PermissionError as exc:
        raise PermissionError(
            f"Cannot read {config_path} ({exc}). If running inside a sandbox, retry with sandbox bypassed."
        ) from exc

    if registry:
        projects = registry.get("projects", {})
        for key, entry in projects.items():
            lp = entry.get("local_path")
            if lp and Path(os.path.expanduser(lp)).resolve() == resolved_cwd:
                matched_key = key
                break
            if url and key.lower() in url.lower():
                matched_key = key
                break

        if matched_key and projects[matched_key].get("languages"):
            return list(projects[matched_key]["languages"])

    detected = detect_languages(resolved_cwd)
    if matched_key and detected:
        registry["projects"][matched_key]["languages"] = detected
        with config_path.open("w", encoding="utf-8") as fh:
            json.dump(registry, fh, indent=2)
            fh.write("\n")
    return detected


def ensure_tool(binary: str) -> None:
    """Raise a clear error with install hint if a required CLI binary is missing."""
    if not shutil.which(binary):
        hint = TOOL_INSTALL_HINTS.get(binary, f"Install `{binary}` and ensure it is in PATH")
        raise RuntimeError(f"MISSING_TOOL: `{binary}` is not installed. Install with: {hint}")


def get_changed_files(platform: str, target: str | None, base: str, cwd: Path) -> list[str]:
    """Collect changed file paths from MR/PR diff or local git diff."""
    if platform == "gitlab":
        ensure_tool("glab")
        cmd = ["glab", "mr", "diff"] + ([target] if target else [])
        res = run_cmd(cmd, cwd)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "glab mr diff failed")
        files = re.findall(r"^diff --git a/.+? b/(.+)$", res.stdout, flags=re.MULTILINE)
    elif platform == "github":
        ensure_tool("gh")
        cmd = ["gh", "pr", "diff"] + ([target] if target else []) + ["--name-only"]
        res = run_cmd(cmd, cwd)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "gh pr diff failed")
        files = [line.strip() for line in res.stdout.splitlines() if line.strip()]
    else:
        ensure_tool("git")
        res = run_cmd(["git", "diff", "--name-only", f"origin/{base}...HEAD"], cwd)
        if res.returncode != 0:
            res = run_cmd(["git", "diff", "--name-only", "HEAD"], cwd)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "git diff --name-only failed")
        files = [line.strip() for line in res.stdout.splitlines() if line.strip()]

    deduped: list[str] = []
    seen: set[str] = set()
    for f in files:
        if f not in seen and (cwd / f).is_file():
            seen.add(f)
            deduped.append(f)
    return deduped


def get_changed_lines(base: str, files: list[str], cwd: Path) -> dict[str, set[int]] | None:
    """Return a map of rel_path -> set of added/modified line numbers from git diff, or None if unavailable."""
    if not files or not shutil.which("git"):
        return None

    diff_stdout = ""
    for ref in (f"origin/{base}...HEAD", f"{base}...HEAD", "HEAD"):
        res = run_cmd(["git", "diff", "--unified=0", "--no-color", ref, "--", *files], cwd)
        if res.returncode == 0:
            diff_stdout = res.stdout
            break
    else:
        return None

    changed: dict[str, set[int]] = {f: set() for f in files}
    current_file: str | None = None
    for line in diff_stdout.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            changed.setdefault(current_file, set())
        elif line.startswith("+++ "):
            current_file = None
        elif line.startswith("@@ ") and current_file:
            m = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2)) if m.group(2) is not None else 1
                if count > 0:
                    changed[current_file].update(range(start, start + count))
    return changed


def line_in_changed(
    rel_path: str,
    start_line: int,
    end_line: int | None,
    changed_lines: dict[str, set[int]] | None,
) -> bool:
    """Return True if [start_line, end_line] overlaps added/modified lines in rel_path."""
    if changed_lines is None:
        return True
    lines = changed_lines.get(rel_path)
    if not lines:
        return False
    end = end_line if end_line is not None and end_line >= start_line else start_line
    return any(ln in lines for ln in range(start_line, end + 1))


def parse_line_range(raw_line: Any) -> tuple[int, int] | None:
    """Parse a line or line-range string like '80' or '80-82'."""
    text = str(raw_line).strip()
    m = re.match(r"^(\d+)(?:-(\d+))?$", text)
    if not m:
        return None
    start = int(m.group(1))
    end = int(m.group(2)) if m.group(2) else start
    return start, end


def find_go_func_end(file_path: Path, start_line: int) -> int:
    """Approximate the closing line of a Go function starting at start_line using brace depth."""
    try:
        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return start_line
    depth = 0
    seen_open = False
    for idx in range(max(0, start_line - 1), len(lines)):
        for ch in lines[idx]:
            if ch == "{":
                depth += 1
                seen_open = True
            elif ch == "}":
                depth -= 1
                if seen_open and depth <= 0:
                    return idx + 1
    return start_line


def trim_lines(text: str, limit: int = 30) -> str:
    """Trim tool output to keep agent context compact."""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join(lines[:limit]) + f"\n... ({len(lines) - limit} more lines)"


def normalize_diag_path(raw_path: str, cwd: Path) -> str:
    """Normalize a diagnostic file path to be relative to cwd."""
    cleaned = raw_path.strip()
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    p = Path(cleaned)
    if p.is_absolute():
        try:
            return str(p.resolve().relative_to(cwd.resolve()))
        except ValueError:
            return cleaned
    return cleaned


def extract_diag_location(line: str, cwd: Path) -> tuple[str, int] | None:
    """Extract (rel_path, line_no) from common linter/compiler diagnostic lines."""
    m = re.search(r"(?:^|\s|\[ERROR\]\s*|\[WARN\]\s*)(?:\./)?([^\s:()]+\.[A-Za-z0-9_]+):(\d+)(?::\d+)?\b", line)
    if m:
        return normalize_diag_path(m.group(1), cwd), int(m.group(2))
    m_tsc = re.match(r"^\s*([^\s(]+\.tsx?)\((\d+),\d+\):", line)
    if m_tsc:
        return normalize_diag_path(m_tsc.group(1), cwd), int(m_tsc.group(2))
    return None


def record_check(
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    name: str,
    cmd: list[str],
    cwd: Path,
    binary: str | None = None,
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run a check tool if installed; otherwise record it in missing_tools and fail-fast."""
    exe = binary or cmd[0]
    if not shutil.which(exe):
        if exe not in missing_tools:
            missing_tools.append(exe)
        return False

    res = run_cmd(cmd, cwd)
    passed = res.returncode == 0
    combined = res.stdout + ("\n" + res.stderr if res.stderr else "")
    if not passed and changed_lines is not None:
        kept: list[str] = []
        matched_any_line_diag = False
        for ln in combined.splitlines():
            loc = extract_diag_location(ln, cwd)
            if loc:
                matched_any_line_diag = True
                rel, ln_no = loc
                if line_in_changed(rel, ln_no, ln_no, changed_lines):
                    kept.append(ln)
        if matched_any_line_diag:
            passed = len(kept) == 0
            combined = "\n".join(kept)
    output = trim_lines(combined)
    checks.append({"tool": name, "passed": passed, "output": output})
    return passed


def run_jscpd_on_files(
    files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run jscpd with backward-compatible --exit-code / --exitCode and diff-line filtering."""
    if shutil.which("jscpd"):
        base_cmd = ["jscpd"]
    elif shutil.which("npx"):
        base_cmd = ["npx", "--no-install", "jscpd"]
    else:
        if "jscpd" not in missing_tools:
            missing_tools.append("jscpd")
        return False

    help_res = run_cmd([*base_cmd, "--help"], cwd)
    help_text = help_res.stdout + "\n" + help_res.stderr
    if "--exit-code" in help_text:
        exit_flag = "--exit-code"
    elif "--exitCode" in help_text:
        exit_flag = "--exitCode"
    else:
        exit_flag = "--exit-code"

    with tempfile.TemporaryDirectory() as tmp_dir:
        cmd = [*base_cmd, "--silent", "--reporters", "json", "--output", tmp_dir, exit_flag, "1", *files]
        res = run_cmd(cmd, cwd)
        combined = res.stdout + ("\n" + res.stderr if res.stderr else "")
        if res.returncode != 0 and any(tok in combined.lower() for tok in ("unknown option", "unknown argument", "error: unknown")):
            alt_flag = "--exitCode" if exit_flag == "--exit-code" else "--exit-code"
            cmd = [*base_cmd, "--silent", "--reporters", "json", "--output", tmp_dir, alt_flag, "1", *files]
            res = run_cmd(cmd, cwd)
            combined = res.stdout + ("\n" + res.stderr if res.stderr else "")

        passed = res.returncode == 0
        report_file = Path(tmp_dir) / "jscpd-report.json"
        if not passed and changed_lines is not None and report_file.is_file():
            try:
                report = json.loads(report_file.read_text(encoding="utf-8"))
                dups = report.get("duplicates", [])
                kept_dups: list[str] = []
                for dup in dups:
                    f1 = dup.get("firstFile", {})
                    f2 = dup.get("secondFile", {})
                    p1 = normalize_diag_path(f1.get("name", ""), cwd)
                    p2 = normalize_diag_path(f2.get("name", ""), cwd)
                    s1 = int(f1.get("startLoc", {}).get("line", 0) or 0)
                    e1 = int(f1.get("endLoc", {}).get("line", s1) or s1)
                    s2 = int(f2.get("startLoc", {}).get("line", 0) or 0)
                    e2 = int(f2.get("endLoc", {}).get("line", s2) or s2)
                    if (s1 > 0 and line_in_changed(p1, s1, e1, changed_lines)) or (
                        s2 > 0 and line_in_changed(p2, s2, e2, changed_lines)
                    ):
                        kept_dups.append(f"{p1}:{s1}-{e1} <-> {p2}:{s2}-{e2}")
                passed = len(kept_dups) == 0
                combined = "\n".join(kept_dups)
            except (OSError, ValueError, json.JSONDecodeError):
                pass

    checks.append({"tool": "jscpd (duplicates)", "passed": passed, "output": trim_lines(combined)})
    return passed


def ensure_dart_pub_get(dart_files: list[str], cwd: Path) -> None:
    """Run flutter/dart pub get in package roots missing .dart_tool/package_config.json (e.g. fresh worktrees)."""
    pkg_roots: list[Path] = []
    seen: set[Path] = set()
    for rel in dart_files:
        cur = (cwd / rel).resolve().parent
        while True:
            if (cur / "pubspec.yaml").is_file():
                if cur not in seen:
                    seen.add(cur)
                    pkg_roots.append(cur)
                break
            if cur == cwd or cur == cur.parent:
                break
            cur = cur.parent

    if (cwd / "pubspec.yaml").is_file() and cwd not in seen:
        pkg_roots.append(cwd)

    for root in pkg_roots:
        try:
            pubspec = (root / "pubspec.yaml").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        if not (root / ".dart_tool" / "package_config.json").exists():
            is_flutter = "sdk: flutter" in pubspec or bool(re.search(r"^\s*flutter\s*:", pubspec, re.MULTILINE))
            if is_flutter and shutil.which("flutter"):
                run_cmd(["flutter", "pub", "get"], root)
            elif shutil.which("dart"):
                run_cmd(["dart", "pub", "get"], root)

        if "build_runner" in pubspec and not (root / ".dart_tool" / "build").exists():
            if shutil.which("dart"):
                run_cmd(["dart", "run", "build_runner", "build", "--delete-conflicting-outputs"], root)
            elif shutil.which("flutter"):
                run_cmd(["flutter", "pub", "run", "build_runner", "build", "--delete-conflicting-outputs"], root)


def run_java_checkstyle(
    java_files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run Gradle or Maven checkstyle scoped to changed Java files and lines."""
    if (cwd / "gradlew").exists():
        tool_name = "gradle checkstyle"
        exe = "./gradlew"
        cmd = ["./gradlew", "-q", "checkstyleMain"]
    elif (cwd / "pom.xml").exists():
        tool_name = "mvn checkstyle"
        exe = "mvn"
        includes = [
            f.split("src/main/java/", 1)[1] if "src/main/java/" in f else f"**/{Path(f).name}"
            for f in java_files
            if "src/test/" not in f
        ]
        if not includes:
            checks.append({"tool": tool_name, "passed": True, "output": ""})
            return True
        cmd = [
            "mvn",
            "-q",
            "-Dcheckstyle.consoleOutput=true",
            f"-Dcheckstyle.includes={','.join(includes)}",
            "checkstyle:check",
        ]
    else:
        return True

    if not shutil.which(exe) and not (exe.startswith("./") and (cwd / exe[2:]).exists()):
        if exe not in missing_tools:
            missing_tools.append(exe)
        return False

    res = run_cmd(cmd, cwd)
    passed = res.returncode == 0
    combined = res.stdout + ("\n" + res.stderr if res.stderr else "")
    if not passed:
        target_set = set(java_files)
        kept: list[str] = []
        matched_any_diag = False
        resolved_cwd = cwd.resolve()
        for ln in combined.splitlines():
            m = re.search(r"([^\s:]+\.java):(\d+)(?::\d+)?:", ln)
            if m:
                matched_any_diag = True
                raw_path = m.group(1)
                ln_no = int(m.group(2))
                try:
                    rel = str(Path(raw_path).resolve().relative_to(resolved_cwd))
                except ValueError:
                    rel = raw_path.lstrip("./")
                if rel in target_set and line_in_changed(rel, ln_no, ln_no, changed_lines):
                    kept.append(ln)
        if matched_any_diag:
            passed = len(kept) == 0
            combined = "\n".join(kept)

    checks.append({"tool": tool_name, "passed": passed, "output": trim_lines(combined)})
    return passed


def run_shared_complexity_and_dup(
    files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run language-agnostic cognitive/cyclomatic complexity & duplicate checks if available."""
    ok = True
    if files:
        ok &= record_check(
            checks,
            missing_tools,
            "lizard (complexity)",
            ["lizard", "-C", "15", "-w", *files],
            cwd,
            changed_lines=changed_lines,
        )
        ok &= run_jscpd_on_files(files, cwd, checks, missing_tools, changed_lines=changed_lines)
    return ok


def run_dupl_on_files(
    go_files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run Go dupl and keep only duplicate clone groups touching changed lines."""
    if not shutil.which("dupl"):
        if "dupl" not in missing_tools:
            missing_tools.append("dupl")
        return False
    if not go_files:
        return True

    res = run_cmd(["dupl", "-t", "50", *go_files], cwd)
    combined = res.stdout + ("\n" + res.stderr if res.stderr else "")
    passed = res.returncode == 0
    if changed_lines is not None and combined.strip():
        groups: list[list[str]] = []
        current: list[str] = []
        for ln in combined.splitlines():
            if ln.strip().startswith("found ") and current:
                groups.append(current)
                current = [ln]
            elif ln.strip():
                current.append(ln)
            elif current:
                groups.append(current)
                current = []
        if current:
            groups.append(current)

        kept_groups: list[str] = []
        for grp in groups:
            touches_diff = False
            for ln in grp:
                m = re.search(r"([^\s:]+\.go):(\d+),(\d+)", ln)
                if m:
                    rel = normalize_diag_path(m.group(1), cwd)
                    if line_in_changed(rel, int(m.group(2)), int(m.group(3)), changed_lines):
                        touches_diff = True
                        break
            if touches_diff:
                kept_groups.append("\n".join(grp))
        if any(re.search(r"[^\s:]+\.go:\d+,\d+", ln) for ln in combined.splitlines()):
            passed = len(kept_groups) == 0
            combined = "\n".join(kept_groups)

    checks.append({"tool": "dupl", "passed": passed, "output": trim_lines(combined)})
    return passed


def run_gitleaks_on_files(
    files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run gitleaks strictly on added/modified lines of changed files."""
    if not shutil.which("gitleaks"):
        if "gitleaks" not in missing_tools:
            missing_tools.append("gitleaks")
        return False
    if not files:
        return True

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_root = Path(tmp_dir)
        for rel in files:
            src = cwd / rel
            if src.is_file():
                dst = tmp_root / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        res = run_cmd(
            ["gitleaks", "detect", "--source", str(tmp_root), "--no-git", "--redact", "--report-format", "json", "--report-path", "-"],
            cwd,
        )
        passed = res.returncode == 0
        output = ""
        if not passed:
            resolved_tmp = tmp_root.resolve()
            findings: list[str] = []
            try:
                raw_findings = json.loads(res.stdout) if res.stdout.strip().startswith("[") else []
            except json.JSONDecodeError:
                raw_findings = []
            for item in raw_findings:
                raw_file = item.get("File", "")
                try:
                    rel_path = str(Path(raw_file).resolve().relative_to(resolved_tmp))
                except ValueError:
                    rel_path = raw_file.replace(str(tmp_root) + "/", "").replace(str(resolved_tmp) + "/", "")
                start_ln = int(item.get("StartLine", 0) or 0)
                end_ln = int(item.get("EndLine", start_ln) or start_ln)
                if start_ln > 0 and not line_in_changed(rel_path, start_ln, end_ln, changed_lines):
                    continue
                line = item.get("StartLine", "?")
                rule = item.get("RuleID", "secret")
                desc = item.get("Description", "Secret detected")
                match = item.get("Match", "REDACTED")
                findings.append(f"{rel_path}:{line} [{rule}] {desc} (match: {match})")
            if raw_findings:
                passed = len(findings) == 0
                output = trim_lines("\n".join(findings)) if findings else ""
            else:
                output = trim_lines(res.stdout + ("\n" + res.stderr if res.stderr else ""))
        checks.append({"tool": "gitleaks (secrets)", "passed": passed, "output": output})
        return passed


def run_gosec_on_files(
    go_files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run gosec on touched Go packages and filter findings strictly to changed lines."""
    if not shutil.which("gosec"):
        if "gosec" not in missing_tools:
            missing_tools.append("gosec")
        return False
    if not go_files:
        return True

    pkgs = sorted({"./" + str(Path(f).parent) if str(Path(f).parent) != "." else "." for f in go_files})
    res = run_cmd(["gosec", "-fmt=json", "-quiet", *pkgs], cwd)
    target_paths = {(cwd / f).resolve() for f in go_files}

    try:
        report = json.loads(res.stdout) if res.stdout.strip().startswith("{") else {}
    except json.JSONDecodeError:
        report = {}

    matched_issues: list[str] = []
    for issue in report.get("Issues", []):
        issue_file = Path(issue.get("file", "")).resolve()
        if issue_file in target_paths:
            rel = str(issue_file.relative_to(cwd))
            ln_range = parse_line_range(issue.get("line", ""))
            if ln_range and not line_in_changed(rel, ln_range[0], ln_range[1], changed_lines):
                continue
            matched_issues.append(
                f"{rel}:{issue.get('line', '?')} [{issue.get('rule_id', '')}/{issue.get('severity', '')}] {issue.get('details', '')}"
            )

    passed = len(matched_issues) == 0
    checks.append(
        {
            "tool": "gosec (Go SAST)",
            "passed": passed,
            "output": trim_lines("\n".join(matched_issues)) if matched_issues else "",
        }
    )
    return passed


def run_gocognit_on_files(
    go_files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    changed_lines: dict[str, set[int]] | None = None,
) -> bool:
    """Run gocognit and filter findings to functions touched by changed lines."""
    if not shutil.which("gocognit"):
        if "gocognit" not in missing_tools:
            missing_tools.append("gocognit")
        return False
    if not go_files:
        return True

    res = run_cmd(["gocognit", "-over", "15", *go_files], cwd)
    raw = res.stdout.strip()
    if res.returncode == 0 or not raw:
        checks.append({"tool": "gocognit", "passed": True, "output": ""})
        return True

    kept: list[str] = []
    for ln in raw.splitlines():
        m = re.search(r"\s([^\s:]+):(\d+):(\d+)$", ln.strip())
        if m:
            rel_file = m.group(1)
            fn_start = int(m.group(2))
            fn_end = find_go_func_end(cwd / rel_file, fn_start)
            if line_in_changed(rel_file, fn_start, fn_end, changed_lines):
                kept.append(ln)
        else:
            kept.append(ln)

    passed = len(kept) == 0
    checks.append({"tool": "gocognit", "passed": passed, "output": trim_lines("\n".join(kept)) if kept else ""})
    return passed


GENERATED_GO_SUFFIXES = (".pb.go", "_grpc.pb.go", ".pb.gw.go", "_mock.go")


def is_generated_go_file(path_str: str) -> bool:
    """Return True for generated Go protobuf/mock files that shouldn't skew checks or coverage."""
    name = Path(path_str).name
    return name.endswith(GENERATED_GO_SUFFIXES) or name.startswith("mock_")


def parse_go_total_coverage(cover_func_stdout: str) -> float | None:
    """Extract total statement coverage percentage from `go tool cover -func` output."""
    for line in reversed(cover_func_stdout.splitlines()):
        if line.startswith("total:"):
            match = re.search(r"(\d+(?:\.\d+)?)%", line)
            if match:
                return float(match.group(1))
    return None


def compute_go_diff_coverage(
    cov_file: str,
    go_files: list[str],
    changed_lines: dict[str, set[int]] | None,
) -> tuple[float | None, int, int, list[str]]:
    """Compute statement coverage strictly over changed Go lines (or changed Go files)."""
    non_test_files = [f for f in go_files if not f.endswith("_test.go")]
    if not non_test_files:
        return None, 0, 0, []

    total_stmts = 0
    covered_stmts = 0
    uncovered_blocks: list[str] = []

    for ln in Path(cov_file).read_text(encoding="utf-8", errors="replace").splitlines():
        if not ln or ln.startswith("mode:"):
            continue
        m = re.match(r"^([^:]+):(\d+)\.\d+,(\d+)\.\d+\s+(\d+)\s+(\d+)$", ln.strip())
        if not m:
            continue
        pkg_file = m.group(1)
        start_ln = int(m.group(2))
        end_ln = int(m.group(3))
        stmts = int(m.group(4))
        count = int(m.group(5))

        matched_rel = next((f for f in non_test_files if pkg_file == f or pkg_file.endswith("/" + f)), None)
        if not matched_rel:
            continue
        if changed_lines is not None and not line_in_changed(matched_rel, start_ln, end_ln, changed_lines):
            continue

        total_stmts += stmts
        if count > 0:
            covered_stmts += stmts
        else:
            uncovered_blocks.append(f"{matched_rel}:{start_ln}-{end_ln} ({stmts} stmts)")

    if total_stmts == 0:
        return None, 0, 0, []
    pct = round(covered_stmts * 100.0 / total_stmts, 1)
    return pct, covered_stmts, total_stmts, uncovered_blocks[:20]


def run_go_coverage(
    go_files: list[str],
    cwd: Path,
    min_coverage: float,
    changed_lines: dict[str, set[int]] | None = None,
) -> dict[str, Any]:
    """Run go test coverage strictly for changed lines in touched Go files."""
    if not shutil.which("go"):
        return {"tool": "go test", "skipped": True, "reason": "go binary not found"}
    pkgs = sorted({"./" + str(Path(f).parent) if str(Path(f).parent) != "." else "." for f in go_files})
    with tempfile.NamedTemporaryFile(suffix=".cov", delete=False) as tf:
        cov_file = tf.name
    try:
        res = run_cmd(["go", "test", f"-coverprofile={cov_file}", *pkgs], cwd)
        if res.returncode != 0:
            return {"tool": "go test", "passed": False, "packages": pkgs, "output": trim_lines(res.stdout + "\n" + res.stderr)}

        pct, cov_stmts, tot_stmts, uncovered = compute_go_diff_coverage(cov_file, go_files, changed_lines)
        if pct is None and tot_stmts == 0:
            return {
                "tool": "go test",
                "passed": True,
                "skipped": True,
                "packages": pkgs,
                "reason": "no executable statements in changed Go lines",
            }

        passed = pct is not None and pct >= min_coverage
        result: dict[str, Any] = {
            "tool": "go test",
            "passed": passed,
            "packages": pkgs,
            "coverage_pct": pct,
            "min_coverage_pct": min_coverage,
            "covered_statements": cov_stmts,
            "total_statements": tot_stmts,
            "summary": f"diff coverage: {pct}% ({cov_stmts}/{tot_stmts} statements)",
        }
        if pct is not None and pct < min_coverage:
            result["reason"] = f"diff coverage {pct}% is below required {min_coverage}%"
            if uncovered:
                result["uncovered_lines"] = uncovered
        return result
    finally:
        Path(cov_file).unlink(missing_ok=True)


def run_java_coverage(cwd: Path, min_coverage: float) -> dict[str, Any]:
    """Run Maven or Gradle JaCoCo test coverage when configured."""
    if (cwd / "pom.xml").exists() and shutil.which("mvn"):
        res = run_cmd(["mvn", "-q", "test", "jacoco:report"], cwd)
        report = cwd / "target/site/jacoco/jacoco.xml"
    elif (cwd / "gradlew").exists():
        res = run_cmd(["./gradlew", "-q", "test", "jacocoTestReport"], cwd)
        report = cwd / "build/reports/jacoco/test/jacocoTestReport.xml"
    else:
        return {"tool": "jacoco", "skipped": True, "reason": "no pom.xml+mvn or ./gradlew found"}

    if res.returncode != 0:
        return {"tool": "jacoco", "passed": False, "output": trim_lines(res.stdout + "\n" + res.stderr)}

    if report.exists():
        root = ET.parse(report).getroot()
        for counter in root.findall("counter"):
            if counter.attrib.get("type") == "LINE":
                covered = int(counter.attrib.get("covered", 0))
                missed = int(counter.attrib.get("missed", 0))
                total = covered + missed
                pct = round((covered / total) * 100, 2) if total else 0.0
                passed = pct >= min_coverage
                result: dict[str, Any] = {
                    "tool": "jacoco",
                    "passed": passed,
                    "line_coverage_pct": pct,
                    "min_coverage_pct": min_coverage,
                    "covered": covered,
                    "missed": missed,
                }
                if not passed:
                    result["reason"] = f"line coverage {pct}% is below required {min_coverage}%"
                return result
    return {"tool": "jacoco", "passed": False, "reason": "jacoco XML report not found to verify >=90% coverage"}


def parse_mr_worktree_branch(url: str) -> str:
    """Derive a deterministic temporary worktree branch name from an MR/PR URL."""
    mr_m = re.search(r"/-/merge_requests/(\d+)", url)
    if mr_m:
        return f"mr-{mr_m.group(1)}"
    pr_m = re.search(r"/pull/(\d+)", url)
    if pr_m:
        return f"pr-{pr_m.group(1)}"
    return "quality-check-wt"


def setup_temp_worktree(url: str, config_path: Path) -> Path:
    """Create an isolated worktree via project-registry when check-code-quality is invoked standalone."""
    resolver = Path(__file__).resolve().parents[2] / "project-registry" / "scripts" / "resolve_project.py"
    branch = parse_mr_worktree_branch(url)
    res = subprocess.run(
        [sys.executable, str(resolver), "--config", str(config_path), "--url", url, "--worktree", branch],
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or res.stdout.strip() or "resolve_project.py failed")
    data = json.loads(res.stdout)
    if data.get("status") != "found":
        raise RuntimeError(f"Repository not found locally for URL: {url}")
    if data.get("worktree_error") or not data.get("worktree_path"):
        raise RuntimeError(f"Failed to create worktree: {data.get('worktree_error', 'unknown error')}")
    return Path(data["worktree_path"]).resolve()


def cleanup_temp_worktree(url: str, worktree_path: Path, config_path: Path) -> None:
    """Remove temporary worktree created for standalone check-code-quality run."""
    resolver = Path(__file__).resolve().parents[2] / "project-registry" / "scripts" / "resolve_project.py"
    subprocess.run(
        [
            sys.executable,
            str(resolver),
            "--config",
            str(config_path),
            "--url",
            url,
            "--remove-worktree",
            str(worktree_path),
            "--delete-branch",
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "run":
        argv = argv[1:]
    parser = argparse.ArgumentParser(prog="check-code-quality run", description="Run MR-scoped linters & Go/Java test coverage.")
    parser.add_argument("--cwd", help="Local repo or worktree directory (omit with --url for standalone auto-worktree)")
    parser.add_argument("--url", help="MR/PR or repo URL (to look up/update languages or auto-create worktree)")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="Path to projects.json")
    parser.add_argument("--platform", choices=["gitlab", "github", "git"], default="git")
    parser.add_argument("--target", help="MR/PR ID or URL")
    parser.add_argument("--base", default="main", help="Base branch for git diff fallback")
    parser.add_argument("--files", nargs="*", help="Explicit changed files (skips diff lookup)")
    parser.add_argument("--min-coverage", type=float, default=90.0, help="Minimum required coverage %% for Go/Java (default: 90.0)")
    parser.add_argument("--security", action="store_true", help="Also run SAST & secret scanners (semgrep, gitleaks, gosec, bandit)")
    parser.add_argument("--skip-coverage", action="store_true", help="Skip Go/Java test coverage")
    args = parser.parse_args(argv)

    if not args.cwd and not args.url:
        parser.error("Either --cwd or --url is required")

    config_path = Path(os.path.expanduser(args.config))
    temp_worktree: Path | None = None

    try:
        if args.cwd:
            cwd = Path(os.path.expanduser(args.cwd)).resolve()
        else:
            temp_worktree = setup_temp_worktree(args.url, config_path)
            cwd = temp_worktree
            if args.platform == "git" and ("/-/merge_requests/" in args.url or "/pull/" in args.url):
                args.platform = "gitlab" if "/-/merge_requests/" in args.url else "github"
                args.target = args.target or args.url
        languages = resolve_or_update_languages(config_path, cwd, args.url)
        raw_changed = args.files if args.files is not None else get_changed_files(args.platform, args.target, args.base, cwd)
        changed_files = [f for f in raw_changed if (cwd / f).is_file()]
        changed_lines = get_changed_lines(args.base, changed_files, cwd)

        checks: list[dict[str, Any]] = []
        missing_tools: list[str] = []
        coverage: dict[str, Any] = {}
        all_passed = True

        def files_for(lang: str) -> list[str]:
            exts = LANG_EXTENSIONS.get(lang, ())
            return [f for f in changed_files if f.endswith(exts)]

        run_languages = list(languages)
        for extra_lang in LANG_EXTENSIONS:
            if extra_lang not in run_languages and files_for(extra_lang):
                run_languages.append(extra_lang)

        for lang in run_languages:
            lang_files = files_for(lang)
            if not lang_files:
                continue

            if lang == "go":
                non_gen_go_files = [f for f in lang_files if not is_generated_go_file(f)]
                if non_gen_go_files:
                    if shutil.which("golangci-lint"):
                        all_passed &= record_check(
                            checks,
                            missing_tools,
                            "golangci-lint",
                            ["golangci-lint", "run", f"--new-from-rev=origin/{args.base}"],
                            cwd,
                            changed_lines=changed_lines,
                        )
                    elif shutil.which("go"):
                        pkgs = sorted({"./" + str(Path(f).parent) if str(Path(f).parent) != "." else "." for f in non_gen_go_files})
                        all_passed &= record_check(checks, missing_tools, "go vet", ["go", "vet", *pkgs], cwd, changed_lines=changed_lines)
                    all_passed &= run_gocognit_on_files(non_gen_go_files, cwd, checks, missing_tools, changed_lines)
                    all_passed &= run_dupl_on_files(non_gen_go_files, cwd, checks, missing_tools, changed_lines)
                    if not args.skip_coverage:
                        cov = run_go_coverage(non_gen_go_files, cwd, args.min_coverage, changed_lines)
                        coverage["go"] = cov
                        if cov.get("passed") is False:
                            all_passed = False
                elif not args.skip_coverage:
                    coverage["go"] = {"tool": "go test", "skipped": True, "reason": "only generated Go files changed"}

            elif lang == "java":
                all_passed &= run_java_checkstyle(lang_files, cwd, checks, missing_tools, changed_lines)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools, changed_lines)
                if not args.skip_coverage:
                    cov = run_java_coverage(cwd, args.min_coverage)
                    coverage["java"] = cov
                    if cov.get("passed") is False:
                        all_passed = False

            elif lang == "dart":
                ensure_dart_pub_get(lang_files, cwd)
                all_passed &= record_check(checks, missing_tools, "dart analyze", ["dart", "analyze", *lang_files], cwd, changed_lines=changed_lines)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools, changed_lines)

            elif lang == "python":
                if shutil.which("ruff"):
                    all_passed &= record_check(checks, missing_tools, "ruff", ["ruff", "check", *lang_files], cwd, changed_lines=changed_lines)
                else:
                    all_passed &= record_check(checks, missing_tools, "flake8", ["flake8", *lang_files], cwd, changed_lines=changed_lines)
                all_passed &= record_check(checks, missing_tools, "radon (complexity)", ["radon", "cc", "-s", "-n", "C", *lang_files], cwd)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools, changed_lines)

            elif lang == "swift":
                cmd = ["swiftlint", "lint", "--quiet"]
                for f in lang_files:
                    cmd.extend(["--path", f])
                all_passed &= record_check(checks, missing_tools, "swiftlint", cmd, cwd, changed_lines=changed_lines)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools, changed_lines)

            elif lang == "kotlin":
                if shutil.which("ktlint"):
                    all_passed &= record_check(checks, missing_tools, "ktlint", ["ktlint", *lang_files], cwd, changed_lines=changed_lines)
                elif (cwd / "gradlew").exists():
                    all_passed &= record_check(checks, missing_tools, "gradle detekt", ["./gradlew", "-q", "detekt"], cwd, binary="./gradlew", changed_lines=changed_lines)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools, changed_lines)

            elif lang in ("javascript", "typescript"):
                eslint_bin = "eslint" if shutil.which("eslint") else ("npx" if shutil.which("npx") else None)
                if eslint_bin == "eslint":
                    all_passed &= record_check(checks, missing_tools, "eslint", ["eslint", *lang_files], cwd, changed_lines=changed_lines)
                elif eslint_bin == "npx":
                    all_passed &= record_check(checks, missing_tools, "eslint", ["npx", "--no-install", "eslint", *lang_files], cwd, binary="npx", changed_lines=changed_lines)
                else:
                    missing_tools.append("eslint")
                if lang == "typescript" and (cwd / "tsconfig.json").exists() and shutil.which("npx"):
                    all_passed &= record_check(checks, missing_tools, "tsc", ["npx", "--no-install", "tsc", "--noEmit"], cwd, binary="npx", changed_lines=changed_lines)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools, changed_lines)

        if args.security and changed_files:
            non_gen_files = [f for f in changed_files if not is_generated_go_file(f)]
            if non_gen_files:
                all_passed &= record_check(
                    checks,
                    missing_tools,
                    "semgrep (SAST)",
                    ["semgrep", "--config", "auto", "--error", "--quiet", *non_gen_files],
                    cwd,
                    changed_lines=changed_lines,
                )
                all_passed &= run_gitleaks_on_files(non_gen_files, cwd, checks, missing_tools, changed_lines)
            if "go" in languages:
                go_changed = [f for f in files_for("go") if not is_generated_go_file(f)]
                if go_changed:
                    all_passed &= run_gosec_on_files(go_changed, cwd, checks, missing_tools, changed_lines)
            if "python" in languages:
                py_files = files_for("python")
                if py_files:
                    all_passed &= record_check(
                        checks,
                        missing_tools,
                        "bandit (Python SAST)",
                        ["bandit", "-q", *py_files],
                        cwd,
                        changed_lines=changed_lines,
                    )

        install_hints = {
            tool: TOOL_INSTALL_HINTS[tool]
            for tool in missing_tools
            if tool in TOOL_INSTALL_HINTS
        }
        if missing_tools:
            all_passed = False

        print(
            json.dumps(
                {
                    "languages": run_languages,
                    "changed_files": changed_files,
                    "checks": checks,
                    "coverage": coverage,
                    "missing_tools": missing_tools,
                    "install_hints": install_hints,
                    "all_tools_available": len(missing_tools) == 0,
                    "passed": all_passed,
                },
                indent=2,
            )
        )
        return 0 if all_passed else 1
    except Exception as exc:
        print(json.dumps({"passed": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 1
    finally:
        if temp_worktree is not None and args.url:
            cleanup_temp_worktree(args.url, temp_worktree, config_path)


if __name__ == "__main__":
    raise SystemExit(main())
