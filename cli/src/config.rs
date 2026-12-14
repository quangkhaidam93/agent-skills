use anyhow::{Context, Result};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum InstallMode {
    Copy,
    Symlink,
}

impl Default for InstallMode {
    fn default() -> Self {
        Self::Copy
    }
}

impl std::fmt::Display for InstallMode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Copy => write!(f, "copy"),
            Self::Symlink => write!(f, "symlink"),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Config {
    #[serde(default = "default_skills_dir")]
    pub skills_dir: String,
    #[serde(default = "default_bin_dir")]
    pub bin_dir: String,
    #[serde(default = "default_repo_url")]
    pub repo_url: String,
    #[serde(default = "default_branch")]
    pub branch: String,
    #[serde(default)]
    pub local_repo_path: Option<String>,
    #[serde(default)]
    pub install_mode: InstallMode,
}

fn default_skills_dir() -> String {
    "~/.agents/skills".to_string()
}

fn default_bin_dir() -> String {
    "~/.local/bin".to_string()
}

fn default_repo_url() -> String {
    "https://github.com/quangkhaidam93/agent-skills.git".to_string()
}

fn default_branch() -> String {
    "master".to_string()
}

impl Default for Config {
    fn default() -> Self {
        Self {
            skills_dir: default_skills_dir(),
            bin_dir: default_bin_dir(),
            repo_url: default_repo_url(),
            branch: default_branch(),
            local_repo_path: None,
            install_mode: InstallMode::Copy,
        }
    }
}

impl Config {
    pub fn config_dir() -> PathBuf {
        if let Ok(custom) = std::env::var("AGSKILLS_CONFIG_DIR") {
            return PathBuf::from(custom);
        }
        dirs::home_dir()
            .unwrap_or_else(|| PathBuf::from("."))
            .join(".config")
            .join("agent-skills")
    }

    pub fn config_file() -> PathBuf {
        Self::config_dir().join("config.json")
    }

    pub fn cache_repo_dir() -> PathBuf {
        if let Ok(custom) = std::env::var("AGSKILLS_CACHE_DIR") {
            return PathBuf::from(custom);
        }
        dirs::home_dir()
            .unwrap_or_else(|| PathBuf::from("."))
            .join(".cache")
            .join("agent-skills")
            .join("repo")
    }

    pub fn load() -> Result<Self> {
        let path = Self::config_file();
        if !path.exists() {
            return Ok(Self::default());
        }
        let content = fs::read_to_string(&path)
            .with_context(|| format!("Failed to read config from {}", path.display()))?;
        let cfg: Self = serde_json::from_str(&content)
            .with_context(|| format!("Failed to parse config at {}", path.display()))?;
        Ok(cfg)
    }

    pub fn save(&self) -> Result<()> {
        let dir = Self::config_dir();
        fs::create_dir_all(&dir)
            .with_context(|| format!("Failed to create config dir {}", dir.display()))?;
        let path = Self::config_file();
        let json = serde_json::to_string_pretty(self)?;
        fs::write(&path, format!("{json}\n"))
            .with_context(|| format!("Failed to write config to {}", path.display()))?;
        Ok(())
    }

    pub fn resolved_skills_dir(&self) -> PathBuf {
        expand_tilde(&self.skills_dir)
    }

    pub fn resolved_bin_dir(&self) -> PathBuf {
        expand_tilde(&self.bin_dir)
    }

    pub fn resolved_local_repo(&self) -> Option<PathBuf> {
        self.local_repo_path
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .map(expand_tilde)
    }
}

pub fn expand_tilde(raw: &str) -> PathBuf {
    let trimmed = raw.trim();
    if trimmed == "~" {
        return dirs::home_dir().unwrap_or_else(|| PathBuf::from("~"));
    }
    if let Some(rest) = trimmed.strip_prefix("~/") {
        if let Some(home) = dirs::home_dir() {
            return home.join(rest);
        }
    }
    Path::new(trimmed).to_path_buf()
}
