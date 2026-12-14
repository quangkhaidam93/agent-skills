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

> Run commands directly using the `code-reviewer`, `check-code-quality`, and `project-registry` binaries (installed in `~/.local/bin`, single-line, no `python3` wrapper, no heredocs or unnecessary quotes).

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
   - Use the returned `cwd`, `review_files`, `skipped_generated_files`, and `diff`.

2. **Run `check-code-quality` + SAST/secret scans (fail-fast):**
   ```bash
   check-code-quality run --cwd <cwd> --files <review_files> --base <base_branch> --security
   ```
   - **Fail-fast:** if `"passed": false`, **stop immediately** and report the failing linter/duplicate/coverage/security results to the user without proceeding to Phase 2.
   - **Missing tools:** if `missing_tools` is non-empty, show `install_hints` from the JSON output to the user.

## Phase 2 — Env config sync & review non-generated changes

1. **Check environment config synchronization** (whenever any env config file like `dev.toml`, `.env.qc`, `staging.yaml`, `prod.json` is in `review_files`):
   Write the diff from step 1 to a scratch file (e.g. `/tmp/review_diff.patch`) and pass `--diff-file` (avoid `<< 'EOF'` heredocs):
   ```bash
   code-reviewer env-sync --cwd <cwd> --diff-file /tmp/review_diff.patch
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

Write your findings JSON (`{"scope": ..., "files_reviewed": ..., "skipped_generated": ..., "findings": [...]}`) to a scratch file (e.g. `/tmp/review_findings.json`) and pass `--input` (avoid `<< 'EOF'` heredocs):

```bash
code-reviewer export --input /tmp/review_findings.json
```

- **When user asks to save/export a table file:** add `--output <cwd>/code-review-report.md` (or user-specified path).

## Cleanup worktree

After the review finishes (including when stopping early in Phase 1), always remove the temporary MR/PR worktree if one was created:

```bash
project-registry worktree-remove --url <MR_OR_PR_URL> --target <cwd> --delete-branch
```
