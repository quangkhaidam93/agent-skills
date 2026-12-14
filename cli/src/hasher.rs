use anyhow::{Context, Result};
use sha2::{Digest, Sha256};
use std::fs;
use std::path::Path;

pub fn should_ignore(rel_path: &str) -> bool {
    let parts: Vec<&str> = rel_path.split('/').collect();
    if parts.iter().any(|p| *p == "__pycache__" || *p == ".git") {
        return true;
    }
    if let Some(name) = parts.last() {
        if *name == ".DS_Store" || *name == ".skill-meta.json" || name.ends_with(".pyc") {
            return true;
        }
    }
    false
}

pub fn hash_entries(entries: &[(String, Vec<u8>)]) -> String {
    let mut sorted: Vec<(&str, &[u8])> = entries
        .iter()
        .filter(|(p, _)| !should_ignore(p))
        .map(|(p, b)| (p.as_str(), b.as_slice()))
        .collect();
    sorted.sort_by(|a, b| a.0.cmp(b.0));

    let mut hasher = Sha256::new();
    for (path, bytes) in sorted {
        hasher.update(path.as_bytes());
        hasher.update([0u8]);
        hasher.update(bytes);
        hasher.update([0u8]);
    }
    format!("{:x}", hasher.finalize())
}

pub fn hash_dir(dir: &Path) -> Result<String> {
    let mut entries = Vec::new();
    collect_dir_entries(dir, dir, &mut entries)?;
    Ok(hash_entries(&entries))
}

fn collect_dir_entries(
    root: &Path,
    current: &Path,
    out: &mut Vec<(String, Vec<u8>)>,
) -> Result<()> {
    let read_dir = fs::read_dir(current)
        .with_context(|| format!("Failed to read directory {}", current.display()))?;
    for entry in read_dir {
        let entry = entry?;
        let path = entry.path();
        let rel = path
            .strip_prefix(root)
            .unwrap_or(&path)
            .to_string_lossy()
            .replace('\\', "/");
        if should_ignore(&rel) {
            continue;
        }
        let file_type = entry.file_type()?;
        if file_type.is_dir() {
            collect_dir_entries(root, &path, out)?;
        } else if file_type.is_file() {
            let bytes = fs::read(&path)
                .with_context(|| format!("Failed to read file {}", path.display()))?;
            out.push((rel, bytes));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn hash_matches_between_memory_entries_and_disk_dir() {
        let tmp = tempdir().unwrap();
        fs::create_dir_all(tmp.path().join("scripts/__pycache__")).unwrap();
        fs::write(tmp.path().join("SKILL.md"), b"# Test\n").unwrap();
        fs::write(tmp.path().join("scripts/run.py"), b"print('hi')\n").unwrap();
        fs::write(tmp.path().join("scripts/__pycache__/run.pyc"), b"junk").unwrap();
        fs::write(tmp.path().join(".DS_Store"), b"junk").unwrap();
        fs::write(tmp.path().join(".skill-meta.json"), b"{}").unwrap();

        let disk_hash = hash_dir(tmp.path()).unwrap();
        let mem_hash = hash_entries(&[
            ("scripts/run.py".to_string(), b"print('hi')\n".to_vec()),
            ("SKILL.md".to_string(), b"# Test\n".to_vec()),
        ]);
        assert_eq!(disk_hash, mem_hash);
    }
}
