use crate::config::Config;
use crate::git_sync::{self, CommandManifest};
use crate::skill_manager::{self, SkillInfo, SkillStatus};
use anyhow::{bail, Context, Result};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CommandStatus {
    UpToDate,
    UpdateAvailable,
    NotLinked,
    Broken,
    Conflict,
}

impl CommandStatus {
    pub fn label(&self) -> &'static str {
        match self {
            Self::UpToDate => "Up-to-date",
            Self::UpdateAvailable => "Update available",
            Self::NotLinked => "Not linked",
            Self::Broken => "Broken",
            Self::Conflict => "Conflict",
        }
    }
}

#[derive(Debug, Clone)]
pub struct CommandInfo {
    pub manifest: CommandManifest,
    pub status: CommandStatus,
    pub bin_path: PathBuf,
    pub current_target: Option<PathBuf>,
    pub expected_target: PathBuf,
}

pub fn inspect_commands(
    repo: &Path,
    config: &Config,
    skills: &[SkillInfo],
) -> Result<Vec<CommandInfo>> {
    let manifests = git_sync::read_commands_manifest(repo, &config.branch)?;
    let bin_dir = config.resolved_bin_dir();
    let skills_dir = config.resolved_skills_dir();
    let mut results = Vec::with_capacity(manifests.len());

    for manifest in manifests {
        let bin_path = bin_dir.join(&manifest.name);
        let expected_target = skills_dir.join(&manifest.skill).join(&manifest.script);
        let skill_status = skills
            .iter()
            .find(|s| s.remote.name == manifest.skill)
            .map(|s| s.status);

        let (status, current_target) = match bin_path.symlink_metadata() {
            Err(_) => (CommandStatus::NotLinked, None),
            Ok(meta) => {
                if !meta.file_type().is_symlink() {
                    (CommandStatus::Conflict, None)
                } else {
                    let raw_target = fs::read_link(&bin_path)?;
                    let resolved_target = if raw_target.is_absolute() {
                        raw_target.clone()
                    } else {
                        bin_dir.join(&raw_target)
                    };

                    if !resolved_target.exists() {
                        (CommandStatus::Broken, Some(resolved_target))
                    } else if !paths_match(&resolved_target, &expected_target) {
                        // Symlink points to another location (e.g., old repo root before restructuring)
                        (CommandStatus::UpdateAvailable, Some(resolved_target))
                    } else if matches!(
                        skill_status,
                        Some(SkillStatus::UpdateAvailable | SkillStatus::Modified)
                    ) {
                        (CommandStatus::UpdateAvailable, Some(resolved_target))
                    } else {
                        (CommandStatus::UpToDate, Some(resolved_target))
                    }
                }
            }
        };

        results.push(CommandInfo {
            manifest,
            status,
            bin_path,
            current_target,
            expected_target,
        });
    }

    Ok(results)
}

fn paths_match(a: &Path, b: &Path) -> bool {
    match (fs::canonicalize(a), fs::canonicalize(b)) {
        (Ok(ca), Ok(cb)) => ca == cb,
        _ => a == b,
    }
}

pub fn link_command(
    repo: &Path,
    config: &Config,
    cmd: &CommandManifest,
    force: bool,
) -> Result<()> {
    let skills_dir = config.resolved_skills_dir();
    let skill_dir = skills_dir.join(&cmd.skill);
    if !skill_dir.exists() {
        skill_manager::install_or_update_skill(repo, config, &cmd.skill)?;
    }

    let target = skill_dir.join(&cmd.script);
    if !target.exists() {
        bail!(
            "Target script {} not found after checking skill {}",
            target.display(),
            cmd.skill
        );
    }

    ensure_executable(&target)?;

    let bin_dir = config.resolved_bin_dir();
    fs::create_dir_all(&bin_dir)
        .with_context(|| format!("Failed to create bin dir {}", bin_dir.display()))?;
    let bin_path = bin_dir.join(&cmd.name);

    if let Ok(meta) = bin_path.symlink_metadata() {
        if meta.file_type().is_symlink() {
            fs::remove_file(&bin_path)?;
        } else if force {
            fs::remove_file(&bin_path)?;
        } else {
            bail!(
                "{} already exists and is not a symlink (use --force to replace)",
                bin_path.display()
            );
        }
    }

    #[cfg(unix)]
    std::os::unix::fs::symlink(&target, &bin_path)
        .with_context(|| format!("Failed to symlink {} -> {}", bin_path.display(), target.display()))?;
    #[cfg(not(unix))]
    bail!("Command symlinking is only supported on Unix systems");

    Ok(())
}

pub fn update_command(repo: &Path, config: &Config, cmd: &CommandManifest) -> Result<()> {
    skill_manager::install_or_update_skill(repo, config, &cmd.skill)?;
    link_command(repo, config, cmd, true)
}

pub fn unlink_command(config: &Config, cmd_name: &str) -> Result<()> {
    let bin_path = config.resolved_bin_dir().join(cmd_name);
    let Ok(meta) = bin_path.symlink_metadata() else {
        bail!("Command '{cmd_name}' is not linked at {}", bin_path.display());
    };
    if !meta.file_type().is_symlink() {
        bail!(
            "{} is not a symlink; refusing to remove",
            bin_path.display()
        );
    }
    fs::remove_file(&bin_path)?;
    Ok(())
}

pub fn ensure_executable(path: &Path) -> Result<()> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mut perms = fs::metadata(path)?.permissions();
        let mode = perms.mode();
        if mode & 0o111 == 0 {
            perms.set_mode(mode | 0o755);
            fs::set_permissions(path, perms)?;
        }
    }
    Ok(())
}

pub fn is_in_path(dir: &Path) -> bool {
    let Ok(path_var) = std::env::var("PATH") else {
        return false;
    };
    let canonical_dir = fs::canonicalize(dir).unwrap_or_else(|_| dir.to_path_buf());
    std::env::split_paths(&path_var).any(|p| {
        let cp = fs::canonicalize(&p).unwrap_or(p);
        cp == canonical_dir
    })
}
