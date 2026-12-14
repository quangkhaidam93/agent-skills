use crate::bin_manager::{self, CommandInfo, CommandStatus};
use crate::config::{Config, InstallMode};
use crate::git_sync;
use crate::skill_manager::{self, SkillInfo, SkillStatus};
use crossterm::event::KeyCode;
use ratatui::{
    layout::{Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, Clear, Paragraph, Tabs, Wrap},
    Frame,
};
use std::collections::HashSet;
use std::path::PathBuf;

use super::{commands_tab, settings_tab, skills_tab};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ActiveTab {
    Skills = 0,
    Commands = 1,
    Settings = 2,
}

pub struct App {
    pub tab: ActiveTab,
    pub config: Config,
    pub repo_path: Option<PathBuf>,
    pub skills: Vec<SkillInfo>,
    pub selected_skills: HashSet<String>,
    pub skill_cursor: usize,
    pub commands: Vec<CommandInfo>,
    pub cmd_cursor: usize,
    pub settings_cursor: usize,
    pub editing_buffer: Option<String>,
    pub confirm_delete: Option<String>,
    pub show_detail: bool,
    pub status_message: String,
    pub is_error: bool,
    pub in_path: bool,
}

impl App {
    pub fn new(config: Config) -> Self {
        let in_path = bin_manager::is_in_path(&config.resolved_bin_dir());
        Self {
            tab: ActiveTab::Skills,
            config,
            repo_path: None,
            skills: Vec::new(),
            selected_skills: HashSet::new(),
            skill_cursor: 0,
            commands: Vec::new(),
            cmd_cursor: 0,
            settings_cursor: 0,
            editing_buffer: None,
            confirm_delete: None,
            show_detail: false,
            status_message: "Ready".to_string(),
            is_error: false,
            in_path,
        }
    }

    pub fn set_status(&mut self, msg: impl Into<String>, is_error: bool) {
        self.status_message = msg.into();
        self.is_error = is_error;
    }

    pub fn refresh(&mut self, fetch_remote: bool) {
        self.in_path = bin_manager::is_in_path(&self.config.resolved_bin_dir());
        let repo = match git_sync::ensure_repo(&self.config) {
            Ok(r) => r,
            Err(e) => {
                self.set_status(format!("Repo error: {e}"), true);
                return;
            }
        };

        if fetch_remote {
            if let Err(e) = git_sync::fetch_branch(&repo, &self.config.branch) {
                self.set_status(format!("Fetch warning (using cached): {e}"), true);
            } else {
                self.set_status(
                    format!("Synced with origin/{}", self.config.branch),
                    false,
                );
            }
        }

        match skill_manager::inspect_skills(&repo, &self.config) {
            Ok(skills) => {
                self.skills = skills;
                if self.skill_cursor >= self.skills.len() && !self.skills.is_empty() {
                    self.skill_cursor = self.skills.len() - 1;
                }
            }
            Err(e) => {
                self.set_status(format!("Failed to inspect skills: {e}"), true);
            }
        }

        match bin_manager::inspect_commands(&repo, &self.config, &self.skills) {
            Ok(cmds) => {
                self.commands = cmds;
                if self.cmd_cursor >= self.commands.len() && !self.commands.is_empty() {
                    self.cmd_cursor = self.commands.len() - 1;
                }
            }
            Err(e) => {
                self.set_status(format!("Failed to inspect commands: {e}"), true);
            }
        }

        self.repo_path = Some(repo);
    }

    /// Returns true if the application should quit.
    pub fn handle_key(&mut self, code: KeyCode) -> bool {
        // Handle modals first
        if let Some(skill_name) = self.confirm_delete.clone() {
            match code {
                KeyCode::Char('y') | KeyCode::Char('Y') => {
                    self.confirm_delete = None;
                    match skill_manager::remove_skill(&self.config, &skill_name) {
                        Ok(()) => {
                            self.selected_skills.remove(&skill_name);
                            self.refresh(false);
                            self.set_status(format!("Deleted skill '{skill_name}'"), false);
                        }
                        Err(e) => self.set_status(format!("Delete failed: {e}"), true),
                    }
                }
                KeyCode::Char('n') | KeyCode::Char('N') | KeyCode::Esc => {
                    self.confirm_delete = None;
                    self.set_status("Delete cancelled", false);
                }
                _ => {}
            }
            return false;
        }

        if self.show_detail {
            if matches!(code, KeyCode::Esc | KeyCode::Enter | KeyCode::Char('q')) {
                self.show_detail = false;
            }
            return false;
        }

        if let Some(ref mut buf) = self.editing_buffer {
            match code {
                KeyCode::Esc => {
                    self.editing_buffer = None;
                    self.set_status("Edit cancelled", false);
                }
                KeyCode::Enter => {
                    let val = buf.clone();
                    self.editing_buffer = None;
                    self.apply_setting_edit(val);
                }
                KeyCode::Backspace => {
                    buf.pop();
                }
                KeyCode::Char(c) => {
                    buf.push(c);
                }
                _ => {}
            }
            return false;
        }

        // Global navigation
        match code {
            KeyCode::Char('q') => return true,
            KeyCode::Tab => {
                self.tab = match self.tab {
                    ActiveTab::Skills => ActiveTab::Commands,
                    ActiveTab::Commands => ActiveTab::Settings,
                    ActiveTab::Settings => ActiveTab::Skills,
                };
                return false;
            }
            KeyCode::Char('1') => {
                self.tab = ActiveTab::Skills;
                return false;
            }
            KeyCode::Char('2') => {
                self.tab = ActiveTab::Commands;
                return false;
            }
            KeyCode::Char('3') => {
                self.tab = ActiveTab::Settings;
                return false;
            }
            _ => {}
        }

        match self.tab {
            ActiveTab::Skills => self.handle_skills_key(code),
            ActiveTab::Commands => self.handle_commands_key(code),
            ActiveTab::Settings => self.handle_settings_key(code),
        }
        false
    }

    fn handle_skills_key(&mut self, code: KeyCode) {
        match code {
            KeyCode::Down | KeyCode::Char('j') => {
                if !self.skills.is_empty() {
                    self.skill_cursor = (self.skill_cursor + 1).min(self.skills.len() - 1);
                }
            }
            KeyCode::Up | KeyCode::Char('k') => {
                self.skill_cursor = self.skill_cursor.saturating_sub(1);
            }
            KeyCode::Char(' ') => {
                if let Some(s) = self.skills.get(self.skill_cursor) {
                    let name = s.remote.name.clone();
                    if !self.selected_skills.remove(&name) {
                        self.selected_skills.insert(name);
                    }
                }
            }
            KeyCode::Char('r') => self.refresh(true),
            KeyCode::Enter => {
                if !self.skills.is_empty() {
                    self.show_detail = true;
                }
            }
            KeyCode::Char('i') | KeyCode::Char('u') => {
                let targets = self.target_skill_names();
                self.install_or_update_targets(&targets);
            }
            KeyCode::Char('a') => {
                let targets: Vec<String> = self
                    .skills
                    .iter()
                    .filter(|s| {
                        matches!(
                            s.status,
                            SkillStatus::UpdateAvailable | SkillStatus::NotInstalled
                        )
                    })
                    .map(|s| s.remote.name.clone())
                    .collect();
                if targets.is_empty() {
                    self.set_status("All skills are already up-to-date", false);
                } else {
                    self.install_or_update_targets(&targets);
                }
            }
            KeyCode::Char('d') => {
                if let Some(s) = self.skills.get(self.skill_cursor) {
                    if s.status == SkillStatus::NotInstalled {
                        self.set_status(
                            format!("'{}' is not installed locally", s.remote.name),
                            true,
                        );
                    } else {
                        self.confirm_delete = Some(s.remote.name.clone());
                    }
                }
            }
            _ => {}
        }
    }

    fn target_skill_names(&self) -> Vec<String> {
        if !self.selected_skills.is_empty() {
            return self.selected_skills.iter().cloned().collect();
        }
        self.skills
            .get(self.skill_cursor)
            .map(|s| vec![s.remote.name.clone()])
            .unwrap_or_default()
    }

    fn install_or_update_targets(&mut self, targets: &[String]) {
        let Some(repo) = self.repo_path.clone() else {
            self.set_status("Repository not initialized", true);
            return;
        };
        let mut count = 0usize;
        for name in targets {
            match skill_manager::install_or_update_skill(&repo, &self.config, name) {
                Ok(_) => count += 1,
                Err(e) => {
                    self.set_status(format!("Failed on '{name}': {e}"), true);
                    self.refresh(false);
                    return;
                }
            }
        }
        self.selected_skills.clear();
        self.refresh(false);
        self.set_status(format!("Installed/updated {count} skill(s)"), false);
    }

    fn handle_commands_key(&mut self, code: KeyCode) {
        match code {
            KeyCode::Down | KeyCode::Char('j') => {
                if !self.commands.is_empty() {
                    self.cmd_cursor = (self.cmd_cursor + 1).min(self.commands.len() - 1);
                }
            }
            KeyCode::Up | KeyCode::Char('k') => {
                self.cmd_cursor = self.cmd_cursor.saturating_sub(1);
            }
            KeyCode::Char('r') => self.refresh(true),
            KeyCode::Char('l') => {
                if let (Some(repo), Some(cmd)) =
                    (self.repo_path.clone(), self.commands.get(self.cmd_cursor).cloned())
                {
                    match bin_manager::link_command(&repo, &self.config, &cmd.manifest, false) {
                        Ok(()) => {
                            self.refresh(false);
                            self.set_status(
                                format!("Linked '{}' -> {}", cmd.manifest.name, cmd.expected_target.display()),
                                false,
                            );
                        }
                        Err(e) => self.set_status(format!("Link failed: {e}"), true),
                    }
                }
            }
            KeyCode::Char('L') => {
                if let Some(repo) = self.repo_path.clone() {
                    let cmds: Vec<_> = self
                        .commands
                        .iter()
                        .filter(|c| {
                            matches!(
                                c.status,
                                CommandStatus::NotLinked | CommandStatus::Broken
                            )
                        })
                        .map(|c| c.manifest.clone())
                        .collect();
                    let mut linked = 0usize;
                    for m in &cmds {
                        if let Err(e) = bin_manager::link_command(&repo, &self.config, m, false) {
                            self.set_status(format!("Failed linking '{}': {e}", m.name), true);
                            self.refresh(false);
                            return;
                        }
                        linked += 1;
                    }
                    self.refresh(false);
                    self.set_status(format!("Linked {linked} command(s)"), false);
                }
            }
            KeyCode::Char('u') => {
                if let (Some(repo), Some(cmd)) =
                    (self.repo_path.clone(), self.commands.get(self.cmd_cursor).cloned())
                {
                    match bin_manager::update_command(&repo, &self.config, &cmd.manifest) {
                        Ok(()) => {
                            self.refresh(false);
                            self.set_status(
                                format!("Updated command '{}' and skill '{}'", cmd.manifest.name, cmd.manifest.skill),
                                false,
                            );
                        }
                        Err(e) => self.set_status(format!("Update failed: {e}"), true),
                    }
                }
            }
            KeyCode::Char('a') => {
                if let Some(repo) = self.repo_path.clone() {
                    let cmds: Vec<_> = self
                        .commands
                        .iter()
                        .filter(|c| c.status == CommandStatus::UpdateAvailable)
                        .map(|c| c.manifest.clone())
                        .collect();
                    if cmds.is_empty() {
                        self.set_status("All linked commands are up-to-date", false);
                        return;
                    }
                    for m in &cmds {
                        if let Err(e) = bin_manager::update_command(&repo, &self.config, m) {
                            self.set_status(format!("Failed updating '{}': {e}", m.name), true);
                            self.refresh(false);
                            return;
                        }
                    }
                    self.refresh(false);
                    self.set_status(format!("Updated {} command(s)", cmds.len()), false);
                }
            }
            KeyCode::Char('x') => {
                if let Some(cmd) = self.commands.get(self.cmd_cursor).cloned() {
                    match bin_manager::unlink_command(&self.config, &cmd.manifest.name) {
                        Ok(()) => {
                            self.refresh(false);
                            self.set_status(format!("Unlinked '{}'", cmd.manifest.name), false);
                        }
                        Err(e) => self.set_status(format!("Unlink failed: {e}"), true),
                    }
                }
            }
            _ => {}
        }
    }

    fn handle_settings_key(&mut self, code: KeyCode) {
        match code {
            KeyCode::Down | KeyCode::Char('j') => {
                self.settings_cursor = (self.settings_cursor + 1).min(5);
            }
            KeyCode::Up | KeyCode::Char('k') => {
                self.settings_cursor = self.settings_cursor.saturating_sub(1);
            }
            KeyCode::Enter => match self.settings_cursor {
                0 => self.editing_buffer = Some(self.config.skills_dir.clone()),
                1 => self.editing_buffer = Some(self.config.bin_dir.clone()),
                2 => self.editing_buffer = Some(self.config.branch.clone()),
                3 => {
                    self.config.install_mode = match self.config.install_mode {
                        InstallMode::Copy => InstallMode::Symlink,
                        InstallMode::Symlink => InstallMode::Copy,
                    };
                    self.set_status(
                        format!("install_mode -> {} (press 's' to save)", self.config.install_mode),
                        false,
                    );
                }
                4 => self.editing_buffer = Some(self.config.repo_url.clone()),
                5 => {
                    self.editing_buffer =
                        Some(self.config.local_repo_path.clone().unwrap_or_default())
                }
                _ => {}
            },
            KeyCode::Char('s') => match self.config.save() {
                Ok(()) => {
                    self.refresh(false);
                    self.set_status(
                        format!("Saved config to {}", Config::config_file().display()),
                        false,
                    );
                }
                Err(e) => self.set_status(format!("Save failed: {e}"), true),
            },
            KeyCode::Char('R') => {
                self.config = Config::default();
                if let Err(e) = self.config.save() {
                    self.set_status(format!("Reset failed: {e}"), true);
                } else {
                    self.refresh(false);
                    self.set_status("Reset settings to defaults", false);
                }
            }
            _ => {}
        }
    }

    fn apply_setting_edit(&mut self, val: String) {
        let trimmed = val.trim().to_string();
        match self.settings_cursor {
            0 if !trimmed.is_empty() => self.config.skills_dir = trimmed,
            1 if !trimmed.is_empty() => self.config.bin_dir = trimmed,
            2 if !trimmed.is_empty() => self.config.branch = trimmed,
            4 if !trimmed.is_empty() => self.config.repo_url = trimmed,
            5 => {
                self.config.local_repo_path = if trimmed.is_empty() {
                    None
                } else {
                    Some(trimmed)
                }
            }
            _ => {}
        }
        if let Err(e) = self.config.save() {
            self.set_status(format!("Save failed: {e}"), true);
        } else {
            self.refresh(false);
            self.set_status("Setting updated and saved", false);
        }
    }

    pub fn draw(&self, f: &mut Frame) {
        let chunks = Layout::default()
            .direction(Direction::Vertical)
            .constraints([
                Constraint::Length(3),
                Constraint::Min(10),
                Constraint::Length(3),
            ])
            .split(f.area());

        let titles = vec![
            Line::from(" [1] Skills "),
            Line::from(" [2] Commands (Bin) "),
            Line::from(" [3] Settings "),
        ];
        let tabs = Tabs::new(titles)
            .block(
                Block::default()
                    .borders(Borders::ALL)
                    .title(format!(" agskills — branch: {} ", self.config.branch)),
            )
            .select(self.tab as usize)
            .highlight_style(
                Style::default()
                    .fg(Color::Cyan)
                    .add_modifier(Modifier::BOLD),
            );
        f.render_widget(tabs, chunks[0]);

        match self.tab {
            ActiveTab::Skills => skills_tab::draw(f, chunks[1], self),
            ActiveTab::Commands => commands_tab::draw(f, chunks[1], self),
            ActiveTab::Settings => settings_tab::draw(f, chunks[1], self),
        }

        let path_warn = if !self.in_path {
            format!(" | WARN: {} not in $PATH", self.config.bin_dir)
        } else {
            String::new()
        };
        let status_color = if self.is_error {
            Color::Red
        } else {
            Color::Green
        };
        let footer = Paragraph::new(Line::from(vec![
            Span::styled(
                format!(" {} ", self.status_message),
                Style::default().fg(status_color).add_modifier(Modifier::BOLD),
            ),
            Span::styled(path_warn, Style::default().fg(Color::Yellow)),
        ]))
        .block(Block::default().borders(Borders::ALL).title(" Status "));
        f.render_widget(footer, chunks[2]);

        if let Some(ref name) = self.confirm_delete {
            draw_confirm_modal(f, name);
        } else if self.show_detail {
            if let Some(skill) = self.skills.get(self.skill_cursor) {
                draw_detail_modal(f, skill);
            }
        } else if let Some(ref buf) = self.editing_buffer {
            draw_edit_modal(f, buf);
        }
    }
}

fn centered_rect(percent_x: u16, percent_y: u16, area: Rect) -> Rect {
    let vertical = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Percentage((100 - percent_y) / 2),
            Constraint::Percentage(percent_y),
            Constraint::Percentage((100 - percent_y) / 2),
        ])
        .split(area);
    Layout::default()
        .direction(Direction::Horizontal)
        .constraints([
            Constraint::Percentage((100 - percent_x) / 2),
            Constraint::Percentage(percent_x),
            Constraint::Percentage((100 - percent_x) / 2),
        ])
        .split(vertical[1])[1]
}

fn draw_confirm_modal(f: &mut Frame, skill_name: &str) {
    let area = centered_rect(50, 25, f.area());
    f.render_widget(Clear, area);
    let block = Block::default()
        .borders(Borders::ALL)
        .title(" Confirm Delete ")
        .style(Style::default().fg(Color::Red));
    let text = Paragraph::new(format!(
        "\nRemove skill '{skill_name}' from local skills directory?\n\nPress [y] to confirm, [n] or [Esc] to cancel."
    ))
    .wrap(Wrap { trim: true })
    .block(block);
    f.render_widget(text, area);
}

fn draw_detail_modal(f: &mut Frame, skill: &SkillInfo) {
    let area = centered_rect(80, 75, f.area());
    f.render_widget(Clear, area);
    let block = Block::default()
        .borders(Borders::ALL)
        .title(format!(" {} (Esc to close) ", skill.remote.name));
    let preview: String = skill
        .remote
        .skill_md_content
        .lines()
        .take(60)
        .collect::<Vec<_>>()
        .join("\n");
    let text = Paragraph::new(preview)
        .wrap(Wrap { trim: false })
        .block(block);
    f.render_widget(text, area);
}

fn draw_edit_modal(f: &mut Frame, buffer: &str) {
    let area = centered_rect(60, 22, f.area());
    f.render_widget(Clear, area);
    let block = Block::default()
        .borders(Borders::ALL)
        .title(" Edit Setting (Enter to save, Esc to cancel) ")
        .style(Style::default().fg(Color::Cyan));
    let text = Paragraph::new(format!("\n> {buffer}_")).block(block);
    f.render_widget(text, area);
}
