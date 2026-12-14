use super::app::App;
use crate::skill_manager::SkillStatus;
use ratatui::{
    layout::{Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    widgets::{Block, Borders, Cell, Paragraph, Row, Table, TableState, Wrap},
    Frame,
};

pub fn draw(f: &mut Frame, area: Rect, app: &App) {
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Min(8),
            Constraint::Length(5),
            Constraint::Length(3),
        ])
        .split(area);

    let header = Row::new(vec!["Sel", "Skill", "Status", "Commit", "Date"])
        .style(Style::default().add_modifier(Modifier::BOLD).fg(Color::Cyan));

    let rows: Vec<Row> = app
        .skills
        .iter()
        .map(|s| {
            let sel = if app.selected_skills.contains(&s.remote.name) {
                "[x]"
            } else {
                "[ ]"
            };
            let status_color = match s.status {
                SkillStatus::UpToDate => Color::Green,
                SkillStatus::UpdateAvailable => Color::Yellow,
                SkillStatus::NotInstalled => Color::DarkGray,
                SkillStatus::SymlinkedDev => Color::Blue,
                SkillStatus::Modified => Color::Magenta,
            };
            Row::new(vec![
                Cell::from(sel),
                Cell::from(s.remote.name.clone()),
                Cell::from(s.status.label()).style(Style::default().fg(status_color)),
                Cell::from(s.remote.last_commit.clone()),
                Cell::from(s.remote.last_date.clone()),
            ])
        })
        .collect();

    let table = Table::new(
        rows,
        [
            Constraint::Length(5),
            Constraint::Length(24),
            Constraint::Length(18),
            Constraint::Length(10),
            Constraint::Min(12),
        ],
    )
    .header(header)
    .block(
        Block::default()
            .borders(Borders::ALL)
            .title(format!(" Skills ({}) ", app.config.skills_dir)),
    )
    .row_highlight_style(Style::default().bg(Color::DarkGray).add_modifier(Modifier::BOLD));

    let mut state = TableState::default();
    if !app.skills.is_empty() {
        state.select(Some(app.skill_cursor));
    }
    f.render_stateful_widget(table, chunks[0], &mut state);

    let desc = app
        .skills
        .get(app.skill_cursor)
        .map(|s| format!("{} — {}", s.local_path.display(), s.remote.description))
        .unwrap_or_else(|| "No skills found.".to_string());
    let detail = Paragraph::new(desc)
        .wrap(Wrap { trim: true })
        .block(Block::default().borders(Borders::ALL).title(" Description "));
    f.render_widget(detail, chunks[1]);

    let help = Paragraph::new(
        " [↑/↓] Move | [Space] Select | [i/u] Install/Update | [a] Update All | [d] Delete | [Enter] View SKILL.md | [r] Refresh | [q] Quit",
    )
    .block(Block::default().borders(Borders::ALL).title(" Keys "));
    f.render_widget(help, chunks[2]);
}
