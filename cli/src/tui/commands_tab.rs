use super::app::App;
use crate::bin_manager::CommandStatus;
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

    let header = Row::new(vec!["Command", "Skill", "Status", "Target"])
        .style(Style::default().add_modifier(Modifier::BOLD).fg(Color::Cyan));

    let rows: Vec<Row> = app
        .commands
        .iter()
        .map(|c| {
            let status_color = match c.status {
                CommandStatus::UpToDate => Color::Green,
                CommandStatus::UpdateAvailable => Color::Yellow,
                CommandStatus::NotLinked => Color::DarkGray,
                CommandStatus::Broken | CommandStatus::Conflict => Color::Red,
            };
            let target_str = c
                .current_target
                .as_ref()
                .map(|p| p.display().to_string())
                .unwrap_or_else(|| format!("(expected: {})", c.expected_target.display()));
            Row::new(vec![
                Cell::from(c.manifest.name.clone()),
                Cell::from(c.manifest.skill.clone()),
                Cell::from(c.status.label()).style(Style::default().fg(status_color)),
                Cell::from(target_str),
            ])
        })
        .collect();

    let table = Table::new(
        rows,
        [
            Constraint::Length(22),
            Constraint::Length(22),
            Constraint::Length(18),
            Constraint::Min(25),
        ],
    )
    .header(header)
    .block(
        Block::default()
            .borders(Borders::ALL)
            .title(format!(" Commands ({}) ", app.config.bin_dir)),
    )
    .row_highlight_style(Style::default().bg(Color::DarkGray).add_modifier(Modifier::BOLD));

    let mut state = TableState::default();
    if !app.commands.is_empty() {
        state.select(Some(app.cmd_cursor));
    }
    f.render_stateful_widget(table, chunks[0], &mut state);

    let desc = app
        .commands
        .get(app.cmd_cursor)
        .map(|c| {
            format!(
                "{} -> {}\n{}",
                c.bin_path.display(),
                c.expected_target.display(),
                c.manifest.description
            )
        })
        .unwrap_or_else(|| "No commands declared in skills/commands.json.".to_string());
    let detail = Paragraph::new(desc)
        .wrap(Wrap { trim: true })
        .block(Block::default().borders(Borders::ALL).title(" Details "));
    f.render_widget(detail, chunks[1]);

    let help = Paragraph::new(
        " [↑/↓] Move | [l] Link | [L] Link All | [u] Update | [a] Update All | [x] Unlink | [r] Refresh | [q] Quit",
    )
    .block(Block::default().borders(Borders::ALL).title(" Keys "));
    f.render_widget(help, chunks[2]);
}
