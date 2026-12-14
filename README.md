# agent-skills

Personal collection of Antigravity / agent skills, rules, and the `agskills` Rust CLI/TUI manager.

## Structure

- `skills/` — Agent skills (`project-registry`, `check-code-quality`, `code-reviewer`, `mr-changes-generator`) and `commands.json` manifest
- `rules/` — Shared agent rules and conventions
- `cli/` — `agskills` Rust CLI & TUI (`ratatui` + `clap`)
- `Formula/` — Homebrew formula for `agskills`

## Installation

### Via Homebrew (Recommended)

```bash
brew tap quangkhaidam93/tap
brew install agskills
```

### From Source (Local / Development)

```bash
git clone https://github.com/quangkhaidam93/agent-skills.git
cd agent-skills
./scripts/install.sh
```

## `agskills` Usage

Run `agskills` with no arguments to launch the interactive TUI (3 tabs: **Skills**, **Commands (Bin)**, **Settings**):

- **Skills tab:** Inspect skills on `origin/master`, compare against local `~/.agents/skills`, install, update, or remove skills.
- **Commands (Bin) tab:** Link/unlink skill CLI scripts into `~/.local/bin` (`project-registry`, `check-code-quality`, `code-reviewer`) and see `Up-to-date` / `Update available` status against `origin/master`.
- **Settings tab:** Configure `skills_dir` (default `~/.agents/skills`), `bin_dir`, `branch`, `install_mode` (`copy` / `symlink`), and `repo_url`.

### CLI Subcommands

```bash
agskills                          # Launch TUI
agskills status                   # Show skills & bin command status
agskills install <skill...>       # Install skills from master
agskills update [skill...|--all]  # Update installed skills
agskills remove <skill...>        # Remove local skills
agskills bin list                 # List bin commands & update status
agskills bin link <cmd...|--all>  # Symlink commands into bin_dir
agskills bin update [cmd...|--all]# Update command & skill from master
agskills bin unlink <cmd...>      # Remove command symlinks
agskills config show              # Show ~/.config/agent-skills/config.json
agskills config set skills-dir <path>
```
