mod bin_manager;
mod config;
mod git_sync;
mod hasher;
mod skill_manager;
mod tui;

use anyhow::{bail, Result};
use bin_manager::CommandStatus;
use clap::{Parser, Subcommand};
use config::{Config, InstallMode};
use skill_manager::SkillStatus;

#[derive(Parser)]
#[command(
    name = "agskills",
    version,
    about = "CLI & TUI manager for agent-skills"
)]
struct Cli {
    #[command(subcommand)]
    command: Option<Commands>,
}

#[derive(Subcommand)]
enum Commands {
    /// Show status of skills on master vs local and bin commands
    Status {
        /// Skip git fetch and use cached repo state
        #[arg(long)]
        offline: bool,
    },
    /// Install one or more skills from origin/master
    Install {
        #[arg(required = true)]
        skills: Vec<String>,
    },
    /// Update installed skills (or all skills with --all)
    Update {
        skills: Vec<String>,
        #[arg(long)]
        all: bool,
    },
    /// Remove installed skills from local skills_dir
    Remove {
        #[arg(required = true)]
        skills: Vec<String>,
    },
    /// Manage CLI command symlinks in bin_dir
    Bin {
        #[command(subcommand)]
        action: BinAction,
    },
    /// View or modify agskills configuration
    Config {
        #[command(subcommand)]
        action: ConfigAction,
    },
}

#[derive(Subcommand)]
enum BinAction {
    /// List available commands and their link/update status
    List {
        #[arg(long)]
        offline: bool,
    },
    /// Symlink commands into bin_dir
    Link {
        commands: Vec<String>,
        #[arg(long)]
        all: bool,
        #[arg(long)]
        force: bool,
    },
    /// Update commands and their underlying skills from master
    Update {
        commands: Vec<String>,
        #[arg(long)]
        all: bool,
    },
    /// Remove command symlinks from bin_dir
    Unlink {
        #[arg(required = true)]
        commands: Vec<String>,
    },
}

#[derive(Subcommand)]
enum ConfigAction {
    /// Print current configuration
    Show,
    /// Update a configuration value
    Set {
        #[command(subcommand)]
        key: ConfigKey,
    },
}

#[derive(Subcommand)]
enum ConfigKey {
    SkillsDir { path: String },
    BinDir { path: String },
    Branch { branch: String },
    RepoUrl { url: String },
    LocalRepo { path: String },
    InstallMode { mode: String },
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    let cfg = Config::load()?;

    let Some(cmd) = cli.command else {
        return tui::run_tui(cfg);
    };

    match cmd {
        Commands::Status { offline } => {
            let repo = prepare_repo(&cfg, !offline)?;
            let skills = skill_manager::inspect_skills(&repo, &cfg)?;
            println!("Skills ({}):", cfg.skills_dir);
            for s in &skills {
                println!(
                    "  {:<24} {:<18} {} ({})",
                    s.remote.name,
                    s.status.label(),
                    s.remote.last_commit,
                    s.remote.last_date
                );
            }
            let cmds = bin_manager::inspect_commands(&repo, &cfg, &skills)?;
            println!("\nCommands ({}):", cfg.bin_dir);
            for c in &cmds {
                println!("  {:<24} {:<18}", c.manifest.name, c.status.label());
            }
            if !bin_manager::is_in_path(&cfg.resolved_bin_dir()) {
                println!("\nNote: {} is not in your $PATH.", cfg.bin_dir);
            }
        }
        Commands::Install { skills } => {
            let repo = prepare_repo(&cfg, true)?;
            for name in skills {
                let dest = skill_manager::install_or_update_skill(&repo, &cfg, &name)?;
                println!("Installed '{}' -> {}", name, dest.display());
            }
        }
        Commands::Update { skills, all } => {
            let repo = prepare_repo(&cfg, true)?;
            let targets = if all || skills.is_empty() {
                skill_manager::inspect_skills(&repo, &cfg)?
                    .into_iter()
                    .filter(|s| s.status == SkillStatus::UpdateAvailable)
                    .map(|s| s.remote.name)
                    .collect::<Vec<_>>()
            } else {
                skills
            };
            if targets.is_empty() {
                println!("All skills are up-to-date.");
            } else {
                for name in targets {
                    let dest = skill_manager::install_or_update_skill(&repo, &cfg, &name)?;
                    println!("Updated '{}' -> {}", name, dest.display());
                }
            }
        }
        Commands::Remove { skills } => {
            for name in skills {
                skill_manager::remove_skill(&cfg, &name)?;
                println!("Removed '{}'", name);
            }
        }
        Commands::Bin { action } => handle_bin(&cfg, action)?,
        Commands::Config { action } => handle_config(cfg, action)?,
    }

    Ok(())
}

fn prepare_repo(cfg: &Config, fetch: bool) -> Result<std::path::PathBuf> {
    let repo = git_sync::ensure_repo(cfg)?;
    if fetch {
        if let Err(e) = git_sync::fetch_branch(&repo, &cfg.branch) {
            eprintln!("Warning: fetch failed ({e}); using cached state.");
        }
    }
    Ok(repo)
}

fn handle_bin(cfg: &Config, action: BinAction) -> Result<()> {
    match action {
        BinAction::List { offline } => {
            let repo = prepare_repo(cfg, !offline)?;
            let skills = skill_manager::inspect_skills(&repo, cfg)?;
            let cmds = bin_manager::inspect_commands(&repo, cfg, &skills)?;
            for c in cmds {
                let target = c
                    .current_target
                    .map(|p| p.display().to_string())
                    .unwrap_or_else(|| "-".to_string());
                println!("{:<22} {:<18} {}", c.manifest.name, c.status.label(), target);
            }
        }
        BinAction::Link {
            commands,
            all,
            force,
        } => {
            let repo = prepare_repo(cfg, true)?;
            let manifests = git_sync::read_commands_manifest(&repo, &cfg.branch)?;
            let targets: Vec<_> = if all {
                manifests
            } else {
                manifests
                    .into_iter()
                    .filter(|m| commands.contains(&m.name))
                    .collect()
            };
            if targets.is_empty() {
                bail!("No matching commands found");
            }
            for m in targets {
                bin_manager::link_command(&repo, cfg, &m, force)?;
                println!("Linked '{}'", m.name);
            }
        }
        BinAction::Update { commands, all } => {
            let repo = prepare_repo(cfg, true)?;
            let skills = skill_manager::inspect_skills(&repo, cfg)?;
            let inspected = bin_manager::inspect_commands(&repo, cfg, &skills)?;
            let targets: Vec<_> = if all || commands.is_empty() {
                inspected
                    .into_iter()
                    .filter(|c| c.status == CommandStatus::UpdateAvailable)
                    .map(|c| c.manifest)
                    .collect()
            } else {
                inspected
                    .into_iter()
                    .filter(|c| commands.contains(&c.manifest.name))
                    .map(|c| c.manifest)
                    .collect()
            };
            if targets.is_empty() {
                println!("All commands are up-to-date.");
            } else {
                for m in targets {
                    bin_manager::update_command(&repo, cfg, &m)?;
                    println!("Updated command '{}' (skill '{}')", m.name, m.skill);
                }
            }
        }
        BinAction::Unlink { commands } => {
            for name in commands {
                bin_manager::unlink_command(cfg, &name)?;
                println!("Unlinked '{}'", name);
            }
        }
    }
    Ok(())
}

fn handle_config(mut cfg: Config, action: ConfigAction) -> Result<()> {
    match action {
        ConfigAction::Show => {
            println!("{}", serde_json::to_string_pretty(&cfg)?);
        }
        ConfigAction::Set { key } => {
            match key {
                ConfigKey::SkillsDir { path } => cfg.skills_dir = path,
                ConfigKey::BinDir { path } => cfg.bin_dir = path,
                ConfigKey::Branch { branch } => cfg.branch = branch,
                ConfigKey::RepoUrl { url } => cfg.repo_url = url,
                ConfigKey::LocalRepo { path } => {
                    cfg.local_repo_path = if path.trim().is_empty() {
                        None
                    } else {
                        Some(path)
                    };
                }
                ConfigKey::InstallMode { mode } => {
                    cfg.install_mode = match mode.to_lowercase().as_str() {
                        "copy" => InstallMode::Copy,
                        "symlink" => InstallMode::Symlink,
                        _ => bail!("Invalid install_mode '{mode}': expected 'copy' or 'symlink'"),
                    };
                }
            }
            cfg.save()?;
            println!("Saved config to {}", Config::config_file().display());
        }
    }
    Ok(())
}
