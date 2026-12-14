---
name: mr-changes-generator
description: "Use this skill to generate a structured and production-ready Merge Request (MR) / Pull Request (PR) description from git diffs, commit messages, PR notes, or by inspecting an MR/PR via glab or gh CLI."
---

# Skill: Merge Request Description Generator

## Role & Goal
You are a senior software engineer responsible for generating clear, structured, and production-ready Merge Request (MR) descriptions from git diffs, commit messages, PR notes, or code changes, and optionally preparing an isolated git worktree when given an MR/PR URL.

## Project Resolution & Worktree Setup
Delegate repository resolution, `scan_roots` discovery, and worktree setup to the **`project-registry`** skill (`../project-registry/SKILL.md`) using `../project-registry/scripts/resolve_project.py`:

1. **Resolve project:**
   ```bash
   python3 ../project-registry/scripts/resolve_project.py --url "<MR_OR_REPO_URL>"
   ```
2. **If `"status": "not_found"` and `scanned_roots` is empty (`[]`):**
   Ask the user for their code root folder (e.g., `~/code`), then run with `--scan-root "<user_code_folder>"` (or use the `project-registry` skill to add `scan_roots`).
3. **If `"status": "found"`:**
   Always create or reuse an isolated worktree before fetching context or running quality checks:
   ```bash
   python3 ../project-registry/scripts/resolve_project.py --url "<MR_OR_REPO_URL>" --worktree "<mr-or-branch-name>"
   ```
   Run `fetch_mr_context.py` and `check-code-quality` inside the returned `worktree_path`.
   **Cleanup (always):** Once finished (including if stopped early by `MISSING_ISSUE_IN_TITLE` or `Code Quality Gate`), remove the temporary worktree:
   ```bash
   python3 ../project-registry/scripts/resolve_project.py --url "<MR_OR_REPO_URL>" --remove-worktree "<worktree_path>" --delete-branch
   ```
4. **If still `"status": "not_found"` after scanning:**
   Present the returned `clone_command` and `suggested_clone_path` to the user. Once cloned, register it with `--register "<cloned_local_path>"`.

## Gathering MR/PR Context
Use `../project-registry/scripts/fetch_mr_context.py` (from the **`project-registry`** skill) to fetch MR/PR metadata and a filtered diff:

```bash
python3 ../project-registry/scripts/fetch_mr_context.py --platform <gitlab|github|git> --target "<mr-id-or-url>" --cwd "<local_or_worktree_path>"
```

- For `gitlab` / `github`, `--target` can be omitted to inspect the current branch's MR/PR.
- **Issue check (fail-fast):** `fetch_mr_context.py` checks whether the MR/PR title contains an issue ID or link (without fetching issue details). If it exits with `MISSING_ISSUE_IN_TITLE` (exit code `2`), **stop immediately and inform the user that the MR/PR title is missing an issue**.
- Pass `--issue-base-url "<url>"` if the project has `issue_base_url` configured so the script outputs a formatted markdown link for `## Issue`.
- If `glab` or `gh` fails due to authentication or missing CLI, ask the user to check `glab auth status` / `gh auth status` instead of guessing the changes.
- Use `--platform git --base <target-branch>` as a local fallback when no remote MR/PR exists yet.

## Code Quality Gate
Before generating the MR description, run the **`check-code-quality`** skill (`../check-code-quality/scripts/run_quality_checks.py`) strictly on the MR's changed files:

```bash
python3 ../check-code-quality/scripts/run_quality_checks.py \
  --cwd "<local_or_worktree_path>" \
  --url "<MR_OR_REPO_URL>" \
  --platform <gitlab|github|git> \
  --target "<mr-id-or-url>" \
  --base "<target-branch>"
```

- **Fail-fast gate:** If any linter check fails, duplicate code check fails, or Go/Java test coverage is `< 90%` (`"passed": false`), **clean up the temporary worktree, stop immediately, report the failing checks/coverage to the user, and do NOT generate the MR description**.
- **Missing tools:** If `missing_tools` is non-empty, show the user the missing tools and their `install_hints` commands from the script output, and leave `[ ] Code follows project style and linter rules.` unchecked until all tools are installed and pass.

## Output Format
Always output the Merge Request description strictly using the following Markdown structure:

````markdown
## Issue
<Issue link or ticket identifier, e.g., JIRA [PROJ-1234](https://jira.example.com/browse/PROJ-1234)>

## Summary & Context
- **Problem / Motivation:** <Explain the issue and why this MR is required>
- **Solution:** <Introduce the feature or fix implemented to address the issue>

## Key Changes
1. <Feature/Change Group 1 Title>
   - **<Allowed Header>:** <Concise detail of what changed>
2. <Feature/Change Group 2 Title>
   - **<Allowed Header>:** <Concise detail of what changed>

## Validation / How to Test
### Prerequisites
- <Migrations, env flags, dependencies, local accounts, or seed/test data (optional)>

### Automated Tests
```bash
<Commands to run unit, integration, or E2E tests (optional)>
```

### Manual Steps / Verification Steps
1. <Step 1: Action/Input, UI step, or cURL command>
2. <Step 2: Verification or query step>

### Expected Result
- <Expected API response/payload, status, UI state, navigation, or database state>

### Negative / Edge Cases
- **<Edge Case Name>:** <Expected behavior on invalid inputs, errors, or offline states (optional)>

## Checklist
- [ ] Code follows project style and linter rules.
- [ ] Added or updated unit/integration tests.
- [ ] No remaining debug logs, comments, or TODOs.
- [ ] Self-tested.
- [ ] Written service/feature documentation.
````

## Categorization Headers for "Key Changes"
Only use the following predefined headers underneath each numbered change:
- **General / Shared:**
  - `Logic`: Business logic updates, validation reordering, fallback handling.
  - `Config`: Service/app configuration additions, updates, or removals.
  - `Breaking changes`: Deprecations, altered existing flows, backward incompatibility.
  - `Performance`: Optimizations to reduce latency, queries, or resource usage.
  - `Docs`: Readme or architecture doc updates.
  - `Script`: Developer tooling, migration, or automation scripts.
  - `Dependencies`: Added, updated, or removed libraries/packages.
- **Backend:**
  - `API`: New or updated REST/GraphQL endpoints.
  - `Data model`: DTOs, schemas, entities, or DB column changes.
  - `Repository`: DB queries, repositories, or access method changes.
  - `Proto`: Protobuf definitions (internal or 3rd-party).
  - `External Resource`: Newly provisioned or changed resources (Redis, Kafka, DB).
- **Frontend:**
  - `UI/Components`: Added, modified, or deleted UI elements/widgets.
  - `API Integration`: Endpoint bindings, polling, or WebSocket handlers.
  - `Navigation`: Route additions, deep-linking, or screen transitions.

## Writing Instructions
1. **Be Concise & Technical:** Avoid fluff. State exact names of classes, methods, endpoints, and variables.
2. **Actionable Testing:** Provide executable cURL commands, test commands, or exact steps under `Validation / How to Test`.
3. **Strict Checklist (Verify Against MR Diff Only):** Keep the exact 5 items in `Checklist`, and evaluate them **strictly on the changed files/lines in the MR diff (never scan the whole project)**:
   - `Added or updated unit/integration tests.`: Mark `[x]` if test files were added or updated in the MR diff; otherwise `[ ]`.
   - `No remaining debug logs, comments, or TODOs.`: Mark `[x]` if added lines in the MR diff have no debug logs (e.g., `console.log`, `fmt.Println`, `print`, `debugger`), commented-out code, or `TODO`/`FIXME`; otherwise `[ ]`.
   - `Written service/feature documentation.`: Mark `[x]` if docs/README/API docs were added or updated in the MR diff; otherwise `[ ]`.
   - `Code follows project style and linter rules.`: Mark `[x]` only when `../check-code-quality/scripts/run_quality_checks.py` (from **`check-code-quality`**) returns `"passed": true` **and** `"all_tools_available": true` (`missing_tools` is empty).
   - `Self-tested.`: Leave `[ ]` for the author unless self-testing was directly verified in this session.
