use crate::config::Config;
use crate::hasher;
use anyhow::{bail, Context, Result};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

#[derive(Debug, Clone)]
pub struct RemoteSkill {
    pub name: String,
    pub description: String,
    pub master_hash: String,
    pub last_commit: String,
    pub last_date: String,
    pub skill_md_content: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CommandManifest {
    pub name: String,
    pub skill: String,
    pub script: String,
    #[serde(default)]
    pub description: String,
}

#[derive(Debug, Deserialize)]
struct CommandsFile {
    commands: Vec<CommandManifest>,
}

pub fn run_git(repo: &Path, args: &[&str]) -> Result<Vec<u8>> {
    let output = Command::new("git")
        .arg("-C")
        .arg(repo)
        .args(args)
        .output()
        .with_context(|| format!("Failed to execute git {:?}", args))?;
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        bail!("git {:?} failed: {}", args, stderr.trim());
    }
    Ok(output.stdout)
}

pub fn ensure_repo(config: &Config) -> Result<PathBuf> {
    if let Some(local) = config.resolved_local_repo() {
        if local.join(".git").exists() {
            return Ok(local);
        }
    }

    let cache = Config::cache_repo_dir();
    if cache.join("HEAD").exists() || cache.join(".git").exists() {
        return Ok(cache);
    }

    if let Some(parent) = cache.parent() {
        fs::create_dir_all(parent)?;
    }

    let status = Command::new("git")
        .args(["clone", "--bare", &config.repo_url])
        .arg(&cache)
        .status()
        .with_context(|| format!("Failed to clone {}", config.repo_url))?;
    if !status.success() {
        bail!("git clone --bare {} failed", config.repo_url);
    }
    Ok(cache)
}

pub fn fetch_branch(repo: &Path, branch: &str) -> Result<()> {
    let refspec = format!("+refs/heads/{branch}:refs/remotes/origin/{branch}");
    run_git(repo, &["fetch", "origin", &refspec, "--quiet"])?;
    Ok(())
}

fn remote_ref(branch: &str) -> String {
    format!("origin/{branch}")
}

struct TreeEntry {
    sha: String,
    rel_path: String,
}

fn ls_skills_tree(repo: &Path, branch: &str) -> Result<BTreeMap<String, Vec<TreeEntry>>> {
    let rref = remote_ref(branch);
    let raw = run_git(repo, &["ls-tree", "-r", "-z", &rref, "--", "skills/"])?;
    let mut grouped: BTreeMap<String, Vec<TreeEntry>> = BTreeMap::new();

    for record in raw.split(|b| *b == 0) {
        if record.is_empty() {
            continue;
        }
        let line = String::from_utf8_lossy(record);
        let Some((meta, full_path)) = line.split_once('\t') else {
            continue;
        };
        let mut meta_parts = meta.split_whitespace();
        let _mode = meta_parts.next();
        let kind = meta_parts.next().unwrap_or("");
        let sha = meta_parts.next().unwrap_or("");
        if kind != "blob" || sha.is_empty() {
            continue;
        }
        let Some(after_skills) = full_path.strip_prefix("skills/") else {
            continue;
        };
        let Some((skill_name, rel_path)) = after_skills.split_once('/') else {
            // Top-level file in skills/ (e.g. commands.json)
            continue;
        };
        grouped
            .entry(skill_name.to_string())
            .or_default()
            .push(TreeEntry {
                sha: sha.to_string(),
                rel_path: rel_path.to_string(),
            });
    }
    Ok(grouped)
}

pub fn list_master_skills(repo: &Path, branch: &str) -> Result<Vec<RemoteSkill>> {
    let grouped = ls_skills_tree(repo, branch)?;
    let rref = remote_ref(branch);
    let mut skills = Vec::new();

    for (skill_name, entries) in grouped {
        if !entries.iter().any(|e| e.rel_path == "SKILL.md") {
            continue;
        }

        let mut mem_entries = Vec::with_capacity(entries.len());
        let mut skill_md_content = String::new();

        for entry in &entries {
            if hasher::should_ignore(&entry.rel_path) {
                continue;
            }
            let blob = run_git(repo, &["cat-file", "blob", &entry.sha])?;
            if entry.rel_path == "SKILL.md" {
                skill_md_content = String::from_utf8_lossy(&blob).to_string();
            }
            mem_entries.push((entry.rel_path.clone(), blob));
        }

        let master_hash = hasher::hash_entries(&mem_entries);
        let fm = parse_frontmatter(&skill_md_content);
        let display_name = fm.get("name").cloned().unwrap_or_else(|| skill_name.clone());
        let description = fm.get("description").cloned().unwrap_or_default();

        let skill_path = format!("skills/{skill_name}");
        let log_out = run_git(
            repo,
            &[
                "log",
                "-1",
                "--format=%h|%cs",
                &rref,
                "--",
                &skill_path,
            ],
        )
        .unwrap_or_default();
        let log_str = String::from_utf8_lossy(&log_out).trim().to_string();
        let (last_commit, last_date) = log_str
            .split_once('|')
            .map(|(c, d)| (c.to_string(), d.to_string()))
            .unwrap_or_else(|| ("-".to_string(), "-".to_string()));

        skills.push(RemoteSkill {
            name: display_name,
            description,
            master_hash,
            last_commit,
            last_date,
            skill_md_content,
        });
    }

    Ok(skills)
}

pub fn read_commands_manifest(repo: &Path, branch: &str) -> Result<Vec<CommandManifest>> {
    let spec = format!("{}:skills/commands.json", remote_ref(branch));
    let raw = run_git(repo, &["show", &spec])
        .with_context(|| format!("Failed to read {spec}"))?;
    let parsed: CommandsFile = serde_json::from_slice(&raw)
        .context("Failed to parse skills/commands.json")?;
    Ok(parsed.commands)
}

pub fn extract_skill_to_dir(
    repo: &Path,
    branch: &str,
    skill_name: &str,
    dest_dir: &Path,
) -> Result<()> {
    let grouped = ls_skills_tree(repo, branch)?;
    let Some(entries) = grouped.get(skill_name) else {
        bail!("Skill '{skill_name}' not found on origin/{branch}");
    };

    if dest_dir.symlink_metadata().is_ok() {
        let meta = dest_dir.symlink_metadata()?;
        if meta.file_type().is_symlink() {
            fs::remove_file(dest_dir)?;
        } else {
            fs::remove_dir_all(dest_dir)?;
        }
    }
    fs::create_dir_all(dest_dir)?;

    for entry in entries {
        if hasher::should_ignore(&entry.rel_path) {
            continue;
        }
        let blob = run_git(repo, &["cat-file", "blob", &entry.sha])?;
        let target_file = dest_dir.join(&entry.rel_path);
        if let Some(parent) = target_file.parent() {
            fs::create_dir_all(parent)?;
        }
        fs::write(&target_file, blob)?;

        #[cfg(unix)]
        if entry.rel_path.starts_with("scripts/")
            && (entry.rel_path.ends_with(".py") || entry.rel_path.ends_with(".sh"))
        {
            use std::os::unix::fs::PermissionsExt;
            let mut perms = fs::metadata(&target_file)?.permissions();
            perms.set_mode(0o755);
            fs::set_permissions(&target_file, perms)?;
        }
    }

    Ok(())
}

pub fn parse_frontmatter(content: &str) -> HashMap<String, String> {
    let mut map = HashMap::new();
    let mut lines = content.lines();
    if lines.next().map(str::trim) != Some("---") {
        return map;
    }
    for line in lines {
        let trimmed = line.trim();
        if trimmed == "---" {
            break;
        }
        if let Some((k, v)) = trimmed.split_once(':') {
            let key = k.trim().to_string();
            let val = v.trim().trim_matches('"').trim_matches('\'').to_string();
            map.insert(key, val);
        }
    }
    map
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_yaml_frontmatter() {
        let md = "---\nname: code-reviewer\ndescription: \"Review code changes\"\n---\n# Title\n";
        let fm = parse_frontmatter(md);
        assert_eq!(fm.get("name").unwrap(), "code-reviewer");
        assert_eq!(fm.get("description").unwrap(), "Review code changes");
    }
}
