use crate::config::{Config, InstallMode};
use crate::git_sync::{self, RemoteSkill};
use crate::hasher;
use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SkillStatus {
    NotInstalled,
    UpToDate,
    UpdateAvailable,
    SymlinkedDev,
    Modified,
}

impl SkillStatus {
    pub fn label(&self) -> &'static str {
        match self {
            Self::NotInstalled => "Not installed",
            Self::UpToDate => "Up-to-date",
            Self::UpdateAvailable => "Update available",
            Self::SymlinkedDev => "Symlinked (Dev)",
            Self::Modified => "Modified",
        }
    }
}

#[derive(Debug, Clone)]
pub struct SkillInfo {
    pub remote: RemoteSkill,
    pub status: SkillStatus,
    pub local_path: PathBuf,
}

#[derive(Debug, Serialize, Deserialize)]
struct SkillMeta {
    master_hash: String,
    commit: String,
}

pub fn inspect_skills(repo: &Path, config: &Config) -> Result<Vec<SkillInfo>> {
    let remote_skills = git_sync::list_master_skills(repo, &config.branch)?;
    let skills_root = config.resolved_skills_dir();
    let mut results = Vec::with_capacity(remote_skills.len());

    for remote in remote_skills {
        let local_path = skills_root.join(&remote.name);
        let status = match local_path.symlink_metadata() {
            Err(_) => SkillStatus::NotInstalled,
            Ok(meta) => {
                if meta.file_type().is_symlink() {
                    SkillStatus::SymlinkedDev
                } else {
                    let local_hash = hasher::hash_dir(&local_path)?;
                    if local_hash == remote.master_hash {
                        SkillStatus::UpToDate
                    } else {
                        let meta_path = local_path.join(".skill-meta.json");
                        if let Ok(raw) = fs::read_to_string(&meta_path) {
                            if let Ok(saved) = serde_json::from_str::<SkillMeta>(&raw) {
                                if saved.master_hash != local_hash {
                                    SkillStatus::Modified
                                } else {
                                    SkillStatus::UpdateAvailable
                                }
                            } else {
                                SkillStatus::UpdateAvailable
                            }
                        } else {
                            SkillStatus::UpdateAvailable
                        }
                    }
                }
            }
        };

        results.push(SkillInfo {
            remote,
            status,
            local_path,
        });
    }

    Ok(results)
}

pub fn install_or_update_skill(
    repo: &Path,
    config: &Config,
    skill_name: &str,
) -> Result<PathBuf> {
    let skills_root = config.resolved_skills_dir();
    fs::create_dir_all(&skills_root)
        .with_context(|| format!("Failed to create skills dir {}", skills_root.display()))?;
    let dest = skills_root.join(skill_name);

    match config.install_mode {
        InstallMode::Copy => {
            let remote_skills = git_sync::list_master_skills(repo, &config.branch)?;
            let remote = remote_skills
                .iter()
                .find(|s| s.name == skill_name)
                .with_context(|| format!("Skill '{skill_name}' not found on {}", config.branch))?;

            git_sync::extract_skill_to_dir(repo, &config.branch, skill_name, &dest)?;
            let meta = SkillMeta {
                master_hash: remote.master_hash.clone(),
                commit: remote.last_commit.clone(),
            };
            fs::write(
                dest.join(".skill-meta.json"),
                serde_json::to_string_pretty(&meta)?,
            )?;
        }
        InstallMode::Symlink => {
            let Some(local_repo) = config.resolved_local_repo() else {
                bail!("Symlink mode requires local_repo_path to be configured in Settings");
            };
            let src = local_repo.join("skills").join(skill_name);
            if !src.exists() {
                bail!("Skill directory not found at {}", src.display());
            }
            if let Ok(meta) = dest.symlink_metadata() {
                if meta.file_type().is_symlink() {
                    fs::remove_file(&dest)?;
                } else {
                    fs::remove_dir_all(&dest)?;
                }
            }
            #[cfg(unix)]
            std::os::unix::fs::symlink(&src, &dest)?;
            #[cfg(not(unix))]
            bail!("Symlink mode is only supported on Unix systems");
        }
    }

    Ok(dest)
}

pub fn remove_skill(config: &Config, skill_name: &str) -> Result<()> {
    let dest = config.resolved_skills_dir().join(skill_name);
    let Ok(meta) = dest.symlink_metadata() else {
        bail!("Skill '{skill_name}' is not installed at {}", dest.display());
    };
    if meta.file_type().is_symlink() {
        fs::remove_file(&dest)?;
    } else {
        fs::remove_dir_all(&dest)?;
    }
    Ok(())
}
