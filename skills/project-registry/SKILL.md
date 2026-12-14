---
name: project-registry
description: "Use this skill whenever managing local code folders (scan_roots), looking up or registering git repositories in ~/.config/agent-skills/projects.json, resolving an MR/PR URL to a local path or isolated git worktree, or fetching filtered MR/PR metadata and diffs via glab or gh. Triggers include: registering workspace folders, finding which local repo matches a GitLab/GitHub URL, setting up a worktree for an MR/PR task, or pulling MR/PR diffs without lockfile noise. Do NOT use for generating MR descriptions themselves (use mr-changes-generator) or for general coding tasks unrelated to repo resolution or MR context."
---

# Project registry, worktree setup, and MR context

Shared repository state lives in `~/.config/agent-skills/projects.json` (schema in `projects.example.json`). Use the `project-registry` CLI directly by name (never prefix `~/.local/bin/`, no `python3` wrapper, no quotes around URLs/paths without spaces so approvals generalize by subcommand). If it fails inside the sandbox with `not found` or `PermissionError` accessing `projects.json`, retry the exact same command name with `BypassSandbox: true`:

| Task | Command |
|---|---|
| **List** `scan_roots` and repos | `project-registry list` |
| **Add** & index a code folder | `project-registry add-root --path <folder> --index` |
| **Resolve** MR/PR URL to local repo | `project-registry resolve --url <url>` |
| **Setup** isolated worktree | `project-registry worktree-add --url <url> --branch <branch>` |
| **Cleanup** worktree | `project-registry worktree-remove --url <url> --target <path-or-branch> --delete-branch` |
| **Fetch** MR/PR metadata & clean diff | `project-registry fetch-mr --platform <gitlab\|github\|git> --target <id-or-url>` |

## Managing `scan_roots` and projects

Never edit `~/.config/agent-skills/projects.json` by hand — always use `project-registry`:

```bash
project-registry list
project-registry add-root --path <folder> --index   # scans up to depth 5, skips node_modules/.worktrees
project-registry remove-root --path <folder>
project-registry register --url <repo_or_mr_url> --path <local_path>
```

- **Key normalization:** `project-registry` strips `.git`, `https://`, `git@`, `/-/merge_requests/...`, and `/pull/...` into `host/namespace/repo`, so HTTPS and SSH remotes match identically.
- **Override config path:** pass `--config <path>` or set `AGENT_SKILLS_PROJECTS_FILE` for testing or isolated registries.

## Resolving MR/PR URLs and worktrees

```bash
project-registry resolve --url <MR_OR_REPO_URL>
```

- **Found (`"status": "found"`):** `project-registry` checks `projects` first, then auto-scans saved `scan_roots` and registers any match. Re-run with `project-registry worktree-add --url <MR_OR_REPO_URL> --branch <branch>` (and optional `--base <branch>`) to `git fetch origin` and create/reuse an isolated worktree without touching the main working tree.
- **Not found, `scanned_roots` is `[]`:** ask the user for their code root folder (e.g. `~/code`), then re-run with `--scan-root <folder>` — if found, that folder is saved to `scan_roots` automatically.
- **Not found after scanning:** present the returned `clone_command` and `suggested_clone_path` (inferred from sibling repos under the same host/namespace, or `scan_roots[0]` / `default_root`). Once cloned, run `project-registry register --url <url> --path <cloned_path>`.

## Fetching MR/PR context — gotchas

```bash
project-registry fetch-mr --platform <gitlab|github|git> --target <mr-id-or-url> --cwd <local_or_worktree_path>
```

- **Fail-fast issue check:** for `gitlab` and `github`, `fetch_mr_context.py` checks the MR/PR title for an issue URL, Jira key (`PROJ-1234`), or `#123` *before* downloading the diff. If it exits with code `2` (`MISSING_ISSUE_IN_TITLE`), **stop immediately and inform the user that the MR/PR title is missing an issue** — do not continue.
- **Link only, no issue details:** never call Jira/issue APIs for full ticket descriptions. Pass `--issue-base-url "<url>"` (from `issue_base_url` in `projects.json` if configured) to format `[KEY](url)` directly.
- **Noise filtering:** lockfiles (`package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `go.sum`, `Cargo.lock`, `*.pb.go`, `*.min.js`, `*.map`) are stripped automatically; diffs truncate at `600` lines (`--max-diff-lines 0` for unlimited).
- **Local fallback:** omit `--target` to inspect the current branch's MR/PR, or use `--platform git --base <target-branch>` when no remote MR/PR exists yet.
- **Auth/CLI errors:** if `glab` or `gh` fails, instruct the user to run `glab auth status` / `gh auth status` instead of guessing changes.

## Dependencies

`python3` (stdlib only) · `git` · `glab` (GitLab CLI) · `gh` (GitHub CLI)
