use std::fs;
use std::path::Path;
use std::process::Command;
use tempfile::tempdir;

fn git(cwd: &Path, args: &[&str]) {
    let out = Command::new("git")
        .current_dir(cwd)
        .args(args)
        .output()
        .expect("git failed to run");
    assert!(
        out.status.success(),
        "git {:?} failed: {}",
        args,
        String::from_utf8_lossy(&out.stderr)
    );
}

fn run_agskills(cfg_dir: &Path, cache_dir: &Path, args: &[&str]) -> String {
    let bin = env!("CARGO_BIN_EXE_agskills");
    let out = Command::new(bin)
        .env("AGSKILLS_CONFIG_DIR", cfg_dir)
        .env("AGSKILLS_CACHE_DIR", cache_dir)
        .args(args)
        .output()
        .expect("agskills failed to run");
    assert!(
        out.status.success(),
        "agskills {:?} failed:\nstdout: {}\nstderr: {}",
        args,
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stdout).to_string()
}

#[test]
fn e2e_skill_and_command_lifecycle() {
    let tmp = tempdir().unwrap();
    let origin_bare = tmp.path().join("origin.git");
    let work_repo = tmp.path().join("work");
    let cfg_dir = tmp.path().join("config");
    let cache_dir = tmp.path().join("cache");
    let skills_dir = tmp.path().join("local_skills");
    let bin_dir = tmp.path().join("local_bin");

    // 1. Setup bare origin & initial master commit
    fs::create_dir_all(&origin_bare).unwrap();
    git(&origin_bare, &["init", "--bare", "-b", "master"]);

    Command::new("git")
        .args(["clone"])
        .arg(&origin_bare)
        .arg(&work_repo)
        .output()
        .unwrap();
    git(&work_repo, &["config", "user.name", "Test"]);
    git(&work_repo, &["config", "user.email", "test@example.com"]);

    fs::create_dir_all(work_repo.join("skills/demo-skill/scripts")).unwrap();
    fs::write(
        work_repo.join("skills/demo-skill/SKILL.md"),
        "---\nname: demo-skill\ndescription: \"Demo skill\"\n---\n# Demo\n",
    )
    .unwrap();
    fs::write(
        work_repo.join("skills/demo-skill/scripts/demo.py"),
        "#!/usr/bin/env python3\nprint('v1')\n",
    )
    .unwrap();
    fs::write(
        work_repo.join("skills/commands.json"),
        r#"{"commands":[{"name":"demo-cmd","skill":"demo-skill","script":"scripts/demo.py","description":"Demo"}]}"#,
    )
    .unwrap();
    git(&work_repo, &["add", "."]);
    git(&work_repo, &["commit", "-m", "init"]);
    git(&work_repo, &["push", "-u", "origin", "master"]);

    // 2. Configure agskills
    run_agskills(
        &cfg_dir,
        &cache_dir,
        &["config", "set", "repo-url", origin_bare.to_str().unwrap()],
    );
    run_agskills(
        &cfg_dir,
        &cache_dir,
        &["config", "set", "skills-dir", skills_dir.to_str().unwrap()],
    );
    run_agskills(
        &cfg_dir,
        &cache_dir,
        &["config", "set", "bin-dir", bin_dir.to_str().unwrap()],
    );

    // 3. Initial status: Not installed & Not linked
    let s1 = run_agskills(&cfg_dir, &cache_dir, &["status"]);
    assert!(s1.contains("demo-skill") && s1.contains("Not installed"));
    assert!(s1.contains("demo-cmd") && s1.contains("Not linked"));

    // 4. Install skill & link command
    run_agskills(&cfg_dir, &cache_dir, &["install", "demo-skill"]);
    run_agskills(&cfg_dir, &cache_dir, &["bin", "link", "demo-cmd"]);

    let s2 = run_agskills(&cfg_dir, &cache_dir, &["status"]);
    assert!(s2.contains("demo-skill") && s2.contains("Up-to-date"));
    assert!(s2.contains("demo-cmd") && s2.contains("Up-to-date"));

    // 5. Push an update to origin/master
    fs::write(
        work_repo.join("skills/demo-skill/scripts/demo.py"),
        "#!/usr/bin/env python3\nprint('v2')\n",
    )
    .unwrap();
    git(&work_repo, &["add", "."]);
    git(&work_repo, &["commit", "-m", "v2"]);
    git(&work_repo, &["push", "origin", "master"]);

    // 6. Status should show Update available for both skill and command
    let s3 = run_agskills(&cfg_dir, &cache_dir, &["status"]);
    assert_eq!(s3.matches("Update available").count(), 2, "status:\n{s3}");

    // 7. Update via bin update
    run_agskills(&cfg_dir, &cache_dir, &["bin", "update", "demo-cmd"]);
    let s4 = run_agskills(&cfg_dir, &cache_dir, &["status"]);
    assert!(!s4.contains("Update available"), "status:\n{s4}");
    assert_eq!(s4.matches("Up-to-date").count(), 2, "status:\n{s4}");

    // 8. Unlink & remove
    run_agskills(&cfg_dir, &cache_dir, &["bin", "unlink", "demo-cmd"]);
    run_agskills(&cfg_dir, &cache_dir, &["remove", "demo-skill"]);
    assert!(!bin_dir.join("demo-cmd").exists());
    assert!(!skills_dir.join("demo-skill").exists());
}
