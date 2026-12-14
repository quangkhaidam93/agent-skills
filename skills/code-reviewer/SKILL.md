---
name: code-reviewer
description: "Use this skill whenever reviewing code changes from an MR/PR URL, the current branch vs master/main, the latest commit, or a specific commit hash. Uses deterministic scripts to resolve scope, filter generated files, run check-code-quality + SAST/secret scans (fail-fast), and sort/export severity-classified findings with summary statistics. Do NOT use for writing MR descriptions (use mr-changes-generator) or only running linters without a review (use check-code-quality)."
---

# Script-first code review workflow

Offload all git/CLI discovery, generated-file filtering, static checks, sorting, and table formatting to scripts:

| Step | Command | Purpose |
|---|---|---|
| **1. Scope & Diff** | `code-reviewer prepare` | Detect MR / commit / `master\|main`, drop generated files, return clean JSON diff |
| **2. Quality & Security** | `check-code-quality run --security` | Run linter, complexity, duplicate, Go/Java coverage (`>=90%`), SAST & secret scan |
| **3. Env Sync** | `code-reviewer env-sync` | Flag added/removed env keys missing in sibling environments (`dev`/`qc`/`stg`/`prod`) |
| **4. Report & Export** | `code-reviewer export` | Sort findings (`Critical` → `High` → `Medium` → `Low`), compute stats, write Markdown table |

> Run commands directly by name (`code-reviewer`, `check-code-quality`, `project-registry` — never prefix `~/.local/bin/`, single-line, no `python3` wrapper, no heredocs or unnecessary quotes). If a command fails inside the sandbox with `not found` or `PermissionError` accessing `~/.config/agent-skills/projects.json`, retry the exact same command name with `BypassSandbox: true`.

## Phase 1 — Prepare context & run quality + security gate

1. **Prepare clean review context in one call:**
   ```bash
   # MR / PR URL:
   code-reviewer prepare --url <MR_OR_PR_URL>

   # Latest commit or specific commit hash:
   code-reviewer prepare --cwd <repo_path> --commit HEAD   # or <commit_hash>

   # Default (current branch vs origin/master or origin/main):
   code-reviewer prepare --cwd <repo_path>
   ```
   - If `"status": "repo_not_found"`, follow `project-registry` to scan/clone first.
   - Use the returned `cwd`, `review_files`, `skipped_generated_files`, `diff_file`, and `diff`.
   - **Never re-run `git diff`:** `diff_file` already contains the **full** non-generated diff. If `diff_truncated` is `true`, read `diff_file` directly with `read_file` (line ranges) instead of running `git -C <cwd> diff ...`.

2. **Run `check-code-quality` + SAST/secret scans (fail-fast):**
   ```bash
   check-code-quality run --cwd <cwd> --files <review_files> --base <base_branch> --security
   ```
   - **Fail-fast:** if `"passed": false`, **stop immediately without proceeding to Phase 2**:
     1. Before removing the temporary worktree, inspect the offending lines in `<cwd>` for each failing check (`checks` and `coverage.low_coverage_functions`) so you can pinpoint the exact code and provide a concrete `Recommended Fix`.
     2. Remove the temporary worktree (if one was created).
     3. Format and return the report using `code-reviewer export` (with `"status": "Stopped at Phase 1 (Fail-Fast)"`, `"gate_status": "Failed"`, `passing_checks`, `failing_checks`, and `worktree_cleanup`) so the output strictly follows the **Unified Output Template** below.
   - **Missing tools:** if `missing_tools` is non-empty, show `install_hints` from the JSON output to the user.

## Phase 2 — Env config sync & review non-generated changes

1. **Check environment config synchronization** (whenever any env config file like `dev.toml`, `.env.qc`, `staging.yaml`, `prod.json` is in `review_files`):
   Pass the `diff_file` returned by step 1 directly (avoid `<< 'EOF'` heredocs):
   ```bash
   code-reviewer env-sync --cwd <cwd> --diff-file <diff_file>
   ```
   - If `sync_gaps` is non-empty (keys added/removed in one env but missing/lingering in sibling envs), report each gap as a `High` (missing in `prod`/`stg`) or `Medium` finding with the exact sibling file and keys to sync.
   - If only `value_only_notes` is present (value changed without adding/removing keys), **do not flag as an error** — just add a brief note reminding the user.

2. Review only `review_files` and `diff` returned by `code-reviewer prepare` (skipping `skipped_generated_files`), focusing on logic bugs, security, error handling, edge cases, and maintainability.

Classify every finding as:
- `Critical` — security vulnerability, data loss/corruption, crash/panic, broken auth
- `High` — functional bug, race condition, unhandled error, wrong business logic
- `Medium` — edge case gap, performance issue, missing validation, maintainability
- `Low` — minor cleanup, naming, style nit

## Phase 3 — Format & optional table file export

Write your findings JSON to a scratch file (e.g. `/tmp/review_findings.json`) and pass `--input` (avoid `<< 'EOF'` heredocs):

```json
{
  "scope": "MR !184 (https://...)",
  "status": "Completed",
  "gate_status": "Passed",
  "files_reviewed": 12,
  "skipped_generated": 3,
  "worktree_cleanup": "Removed /path/to/worktree (branch mr-184)",
  "passing_checks": ["go vet", "gocognit", "dupl", "semgrep (SAST)", "gitleaks (secrets)", "gosec (Go SAST)", "go test (92.4%)"],
  "failing_checks": [],
  "notes": [],
  "findings": [
    {
      "severity": "High",
      "category": "gosec (G115)",
      "location": "internal/services/recovermoney/recall_unfreeze_balance.go:80-82",
      "issue": "Integer overflow conversion `int -> int32` on `int32(amount)`",
      "fix": "Validate bounds (`amount <= math.MaxInt32 && amount >= math.MinInt32`) or use `int64` before casting."
    }
  ]
}
```

```bash
code-reviewer export --input /tmp/review_findings.json
```

- **When user asks to save/export a table file:** add `--output <cwd>/code-review-report.md` (or user-specified path).

## Output Format (Unified Template)

Always present the final report to the user using the exact Markdown structure produced by `code-reviewer export` (for **both** Phase 1 Fail-Fast and Phase 3 Completed reviews) to keep every report consistent:

- **`# Code Review Report`**
- **`## Review Summary`**: `Scope`, `Status` (`Stopped at Phase 1 (Fail-Fast)` or `Completed`), `Files Reviewed`, `Quality & Security Gate`, `Total Issues`, and `Worktree Cleanup` (when applicable).
- **`## Findings (Sorted by Severity)`**: table with columns `Severity | Check / Category | Location | Issue | Recommended Fix`. Every finding MUST specify an exact `file:line` (or `package` / `file:line-range`) and a concrete, actionable `Recommended Fix` (never leave `Location` vague or `Recommended Fix` blank).
- **`## Checks Overview`**: `Failing`, `Passing`, and any `Note` items (e.g., `dupl` advisory blocks or `env-sync` value-only notes).

## Cleanup worktree

After the review finishes (including when stopping early in Phase 1), always remove the temporary MR/PR worktree if one was created:

```bash
project-registry worktree-remove --url <MR_OR_PR_URL> --target <cwd> --delete-branch
```
