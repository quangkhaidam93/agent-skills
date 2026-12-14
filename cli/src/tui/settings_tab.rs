use super::app::App;
use ratatui::{
    layout::{Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    widgets::{Block, Borders, Cell, Paragraph, Row, Table, TableState},
    Frame,
};

pub fn draw(f: &mut Frame, area: Rect, app: &App) {
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([Constraint::Min(8), Constraint::Length(3)])
        .split(area);

    let items = [
        ("skills_dir", app.config.skills_dir.clone()),
        ("bin_dir", app.config.bin_dir.clone()),
        ("branch", app.config.branch.clone()),
        ("install_mode", app.config.install_mode.to_string()),
        ("repo_url", app.config.repo_url.clone()),
        (
            "local_repo_path",
            app.config
                .local_repo_path
                .clone()
                .unwrap_or_else(|| "(none)".to_string()),
        ),
    ];

    let rows: Vec<Row> = items
        .iter()
        .map(|(k, v)| Row::new(vec![Cell::from(*k), Cell::from(v.clone())]))
        .collect();

    let table = Table::new(rows, [Constraint::Length(22), Constraint::Min(30)])
        .header(
            Row::new(vec!["Setting", "Value"])
                .style(Style::default().add_modifier(Modifier::BOLD).fg(Color::Cyan)),
        )
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Settings (~/.config/agent-skills/config.json) "),
        )
        .row_highlight_style(Style::default().bg(Color::DarkGray).add_modifier(Modifier::BOLD));

    let mut state = TableState::default();
    state.select(Some(app.settings_cursor));
    f.render_stateful_widget(table, chunks[0], &mut state);

    let help = Paragraph::new(
        " [↑/↓] Move | [Enter] Edit / Toggle | [s] Save | [R] Reset Defaults | [q] Quit",
    )
    .block(Block::default().borders(Borders::ALL).title(" Keys "));
    f.render_widget(help, chunks[1]);
}
