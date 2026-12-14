---
name: check-code-quality
description: "Use this skill whenever running local static code analysis, linters, cognitive complexity, duplicate code detection, or test coverage (Go and Java only, >=90% required) strictly on the changed files of an MR/PR or git branch. Triggers include: checking MR code quality, running language-specific linters before creating/updating an MR, verifying the linter checklist item in mr-changes-generator, or measuring Go/Java test coverage. Supports Dart, Go, Java, Python, Swift, Kotlin, and JavaScript/TypeScript. Do NOT use for writing MR descriptions (use mr-changes-generator) or managing repo paths (use project-registry)."
---

# MR-scoped code quality, complexity, and coverage

`scripts/run_quality_checks.py` reads `languages` from `~/.config/agent-skills/projects.json` (auto-detecting and saving it if missing), collects **only changed files** in the MR/PR, and runs local tools by language:

| Language | Linter / Static Analysis | Complexity & Duplicates | Test Coverage |
|---|---|---|---|
| **Go** | `golangci-lint` (fallback `go vet`) | `gocognit` · `dupl` | `go test -coverprofile` (changed pkgs) |
| **Java** | `./gradlew checkstyleMain` / `mvn checkstyle:check` | `lizard` · `jscpd` | JaCoCo (`jacoco.xml` / `jacocoTestReport.xml`) |
| **Dart** | `dart analyze` | `lizard` · `jscpd` | — |
| **Python** | `ruff check` (fallback `flake8`) | `radon` · `lizard` · `jscpd` | — |
| **Swift** | `swiftlint lint` | `lizard` · `jscpd` | — |
| **Kotlin** | `ktlint` / `./gradlew detekt` | `lizard` · `jscpd` | — |
| **JS / TS** | `eslint` · `tsc --noEmit` (TS) | `lizard` · `jscpd` | — |

> Use the `check-code-quality run` command directly by name (never prefix `~/.local/bin/`, single-line, no `python3` wrapper, no unnecessary quotes). If it fails inside the sandbox with `not found` or `PermissionError` accessing `~/.config/agent-skills/projects.json`, retry the exact same command name with `BypassSandbox: true`.

## Running checks

```bash
# 1. Called from another skill (caller already manages the worktree via --cwd):
check-code-quality run --cwd <worktree_path> --url <MR_OR_REPO_URL> --platform <gitlab|github|git> --target <mr-id-or-url> --base <target-branch>

# 2. Invoked standalone with an MR/PR URL (auto-creates worktree & removes it when done):
check-code-quality run --url <MR_OR_PR_URL> --base <target-branch>
```

- **Worktree behavior:** When `--cwd` is passed (e.g., from `mr-changes-generator` or `code-reviewer`), no new worktree is created. When invoked standalone with `--url` (and `--cwd` omitted), `run_quality_checks.py` automatically creates a temporary worktree, runs all checks inside it, and deletes the worktree + temporary branch when finished.

- **Changed files only:** never lint the entire repository. Pass `--files f1 f2` to override diff discovery, or `--skip-coverage` when only linting is needed.
- **Auto-detect & persist `languages`:** if the project entry in `~/.config/agent-skills/projects.json` has no `"languages"` field yet, the script detects languages from marker files (`go.mod`, `pom.xml`, `build.gradle(.kts)`, `pubspec.yaml`, `pyproject.toml`, `Package.swift`, `tsconfig.json`, `package.json`) and writes `"languages"` back to `projects.json`. Additionally, if `changed_files` contains files from any other supported language (e.g., `.kt`, `.swift`, `.py`, `.ts`, `.js`, `.go`, `.java`, `.dart`), static checks for those languages are automatically run as well without overwriting the project's primary `languages` config.
- **Missing tools (fail-fast):** tools not installed on the machine are recorded in `missing_tools` with exact commands in `install_hints` (`all_tools_available: false`, `"passed": false`, exit code `1`). Stop and present the `install_hints` commands to the user so they can install them.
- **Test coverage scope & threshold:** coverage is executed **only** for `go` and `java` — never attempt coverage runs for Dart, Python, Swift, Kotlin, or JS/TS under this skill. Coverage must be **>= 90%** (`--min-coverage 90.0` by default); if below 90%, `passed` is `false` and the check fails.
- **Output:** compact JSON with `languages`, `changed_files`, `checks`, `coverage`, `missing_tools`, and `passed` (`true`/`false`).

## Dependencies

`python3` (stdlib only) · `git` · optional per-language CLI tools (`golangci-lint`, `gocognit`, `dupl`, `mvn`/`gradle`, `dart`, `ruff`, `radon`, `swiftlint`, `ktlint`, `eslint`, `tsc`, `lizard`, `jscpd`)
