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


def trim_lines(text: str, limit: int = 30) -> str:
    """Trim tool output to keep agent context compact."""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) <= limit:
        return "\n".join(lines)
    return "\n".join(lines[:limit]) + f"\n... ({len(lines) - limit} more lines)"


def record_check(
    checks: list[dict[str, Any]],
    missing_tools: list[str],
    name: str,
    cmd: list[str],
    cwd: Path,
    binary: str | None = None,
) -> bool:
    """Run a check tool if installed; otherwise record it in missing_tools and fail-fast."""
    exe = binary or cmd[0]
    if not shutil.which(exe):
        if exe not in missing_tools:
            missing_tools.append(exe)
        return False

    res = run_cmd(cmd, cwd)
    passed = res.returncode == 0
    output = trim_lines(res.stdout + ("\n" + res.stderr if res.stderr else ""))
    checks.append({"tool": name, "passed": passed, "output": output})
    return passed


def run_shared_complexity_and_dup(
    files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
) -> bool:
    """Run language-agnostic cognitive/cyclomatic complexity & duplicate checks if available."""
    ok = True
    if files:
        ok &= record_check(checks, missing_tools, "lizard (complexity)", ["lizard", "-C", "15", "-w", *files], cwd)
        jscpd_bin = "jscpd" if shutil.which("jscpd") else ("npx" if shutil.which("npx") else None)
        if jscpd_bin == "jscpd":
            ok &= record_check(checks, missing_tools, "jscpd (duplicates)", ["jscpd", "--silent", "--exitCode", "1", *files], cwd)
        elif jscpd_bin == "npx":
            ok &= record_check(checks, missing_tools, "jscpd (duplicates)", ["npx", "--no-install", "jscpd", "--silent", "--exitCode", "1", *files], cwd, binary="npx")
        else:
            if "jscpd" not in missing_tools:
                missing_tools.append("jscpd")
            ok = False
    return ok


def run_gitleaks_on_files(files: list[str], cwd: Path, checks: list[dict[str, Any]], missing_tools: list[str]) -> bool:
    """Run gitleaks strictly on changed files by staging them into a temporary directory."""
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
                line = item.get("StartLine", "?")
                rule = item.get("RuleID", "secret")
                desc = item.get("Description", "Secret detected")
                match = item.get("Match", "REDACTED")
                findings.append(f"{rel_path}:{line} [{rule}] {desc} (match: {match})")
            output = trim_lines("\n".join(findings)) if findings else trim_lines(res.stdout + ("\n" + res.stderr if res.stderr else ""))
        checks.append({"tool": "gitleaks (secrets)", "passed": passed, "output": output})
        return passed


def run_gosec_on_files(
    go_files: list[str],
    cwd: Path,
    checks: list[dict[str, Any]],
    missing_tools: list[str],
) -> bool:
    """Run gosec on touched Go packages and filter findings strictly to changed Go files."""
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
            rel = issue_file.relative_to(cwd)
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


def run_go_coverage(go_files: list[str], cwd: Path, min_coverage: float) -> dict[str, Any]:
    """Run go test coverage strictly for packages touched by changed Go files."""
    if not shutil.which("go"):
        return {"tool": "go test", "skipped": True, "reason": "go binary not found"}
    pkgs = sorted({"./" + str(Path(f).parent) if str(Path(f).parent) != "." else "." for f in go_files})
    with tempfile.NamedTemporaryFile(suffix=".cov", delete=False) as tf:
        cov_file = tf.name
    try:
        res = run_cmd(["go", "test", f"-coverprofile={cov_file}", *pkgs], cwd)
        if res.returncode != 0:
            return {"tool": "go test", "passed": False, "packages": pkgs, "output": trim_lines(res.stdout + "\n" + res.stderr)}
        cov_res = run_cmd(["go", "tool", "cover", f"-func={cov_file}"], cwd)
        total_line = next((ln for ln in reversed(cov_res.stdout.splitlines()) if ln.startswith("total:")), "")
        pct = parse_go_total_coverage(cov_res.stdout)
        passed = pct is not None and pct >= min_coverage
        result: dict[str, Any] = {
            "tool": "go test",
            "passed": passed,
            "packages": pkgs,
            "coverage_pct": pct,
            "min_coverage_pct": min_coverage,
            "summary": total_line or trim_lines(cov_res.stdout, 10),
        }
        if pct is not None and pct < min_coverage:
            result["reason"] = f"coverage {pct}% is below required {min_coverage}%"
            low_funcs: list[tuple[float, str]] = []
            for ln in cov_res.stdout.splitlines():
                if ln.startswith("total:") or not ln.strip():
                    continue
                m = re.match(r"^(\S+)\s+(\S+)\s+(\d+(?:\.\d+)?)%$", ln.strip())
                if m:
                    fn_pct = float(m.group(3))
                    if fn_pct < min_coverage:
                        low_funcs.append((fn_pct, f"{m.group(1)} {m.group(2)} ({fn_pct}%)"))
            if low_funcs:
                low_funcs.sort(key=lambda x: x[0])
                result["low_coverage_functions"] = [entry for _, entry in low_funcs[:20]]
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

        checks: list[dict[str, Any]] = []
        missing_tools: list[str] = []
        coverage: dict[str, Any] = {}
        all_passed = True

        def files_for(lang: str) -> list[str]:
            exts = LANG_EXTENSIONS.get(lang, ())
            return [f for f in changed_files if f.endswith(exts)]

        for lang in languages:
            lang_files = files_for(lang)
            if not lang_files:
                continue

            if lang == "go":
                non_gen_go_files = [f for f in lang_files if not is_generated_go_file(f)]
                if non_gen_go_files:
                    if shutil.which("golangci-lint"):
                        all_passed &= record_check(checks, missing_tools, "golangci-lint", ["golangci-lint", "run", f"--new-from-rev=origin/{args.base}"], cwd)
                    elif shutil.which("go"):
                        pkgs = sorted({"./" + str(Path(f).parent) if str(Path(f).parent) != "." else "." for f in non_gen_go_files})
                        all_passed &= record_check(checks, missing_tools, "go vet", ["go", "vet", *pkgs], cwd)
                    all_passed &= record_check(checks, missing_tools, "gocognit", ["gocognit", "-over", "15", *non_gen_go_files], cwd)
                    all_passed &= record_check(checks, missing_tools, "dupl", ["dupl", "-t", "50", *non_gen_go_files], cwd)
                    if not args.skip_coverage:
                        cov = run_go_coverage(non_gen_go_files, cwd, args.min_coverage)
                        coverage["go"] = cov
                        if cov.get("passed") is False:
                            all_passed = False
                elif not args.skip_coverage:
                    coverage["go"] = {"tool": "go test", "skipped": True, "reason": "only generated Go files changed"}

            elif lang == "java":
                if (cwd / "gradlew").exists():
                    all_passed &= record_check(checks, missing_tools, "gradle checkstyle", ["./gradlew", "-q", "checkstyleMain"], cwd, binary="./gradlew")
                elif (cwd / "pom.xml").exists():
                    all_passed &= record_check(checks, missing_tools, "mvn checkstyle", ["mvn", "-q", "checkstyle:check"], cwd, binary="mvn")
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools)
                if not args.skip_coverage:
                    cov = run_java_coverage(cwd, args.min_coverage)
                    coverage["java"] = cov
                    if cov.get("passed") is False:
                        all_passed = False

            elif lang == "dart":
                all_passed &= record_check(checks, missing_tools, "dart analyze", ["dart", "analyze", *lang_files], cwd)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools)

            elif lang == "python":
                if shutil.which("ruff"):
                    all_passed &= record_check(checks, missing_tools, "ruff", ["ruff", "check", *lang_files], cwd)
                else:
                    all_passed &= record_check(checks, missing_tools, "flake8", ["flake8", *lang_files], cwd)
                all_passed &= record_check(checks, missing_tools, "radon (complexity)", ["radon", "cc", "-s", "-n", "C", *lang_files], cwd)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools)

            elif lang == "swift":
                cmd = ["swiftlint", "lint", "--quiet"]
                for f in lang_files:
                    cmd.extend(["--path", f])
                all_passed &= record_check(checks, missing_tools, "swiftlint", cmd, cwd)
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools)

            elif lang == "kotlin":
                if shutil.which("ktlint"):
                    all_passed &= record_check(checks, missing_tools, "ktlint", ["ktlint", *lang_files], cwd)
                elif (cwd / "gradlew").exists():
                    all_passed &= record_check(checks, missing_tools, "gradle detekt", ["./gradlew", "-q", "detekt"], cwd, binary="./gradlew")
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools)

            elif lang in ("javascript", "typescript"):
                eslint_bin = "eslint" if shutil.which("eslint") else ("npx" if shutil.which("npx") else None)
                if eslint_bin == "eslint":
                    all_passed &= record_check(checks, missing_tools, "eslint", ["eslint", *lang_files], cwd)
                elif eslint_bin == "npx":
                    all_passed &= record_check(checks, missing_tools, "eslint", ["npx", "--no-install", "eslint", *lang_files], cwd, binary="npx")
                else:
                    missing_tools.append("eslint")
                if lang == "typescript" and (cwd / "tsconfig.json").exists() and shutil.which("npx"):
                    all_passed &= record_check(checks, missing_tools, "tsc", ["npx", "--no-install", "tsc", "--noEmit"], cwd, binary="npx")
                all_passed &= run_shared_complexity_and_dup(lang_files, cwd, checks, missing_tools)

        if args.security and changed_files:
            non_gen_files = [f for f in changed_files if not is_generated_go_file(f)]
            if non_gen_files:
                all_passed &= record_check(checks, missing_tools, "semgrep (SAST)", ["semgrep", "--config", "auto", "--error", "--quiet", *non_gen_files], cwd)
                all_passed &= run_gitleaks_on_files(non_gen_files, cwd, checks, missing_tools)
            if "go" in languages:
                go_changed = [f for f in files_for("go") if not is_generated_go_file(f)]
                if go_changed:
                    all_passed &= run_gosec_on_files(go_changed, cwd, checks, missing_tools)
            if "python" in languages:
                py_files = files_for("python")
                if py_files:
                    all_passed &= record_check(checks, missing_tools, "bandit (Python SAST)", ["bandit", "-q", *py_files], cwd)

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
                    "languages": languages,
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
