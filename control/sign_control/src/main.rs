use crossterm::{
    event::{self, DisableMouseCapture, EnableMouseCapture, Event, KeyCode, KeyModifiers},
    execute,
    terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen},
};
use futures_util::{SinkExt, StreamExt};
use ratatui::{
    backend::CrosstermBackend,
    layout::{Alignment, Constraint, Direction, Layout, Rect},
    style::{Color, Modifier, Style},
    text::{Line, Span},
    widgets::{Block, Borders, List, ListItem, Paragraph, Tabs, Wrap},
    Frame, Terminal,
};
use serde::{Deserialize, Serialize};
use std::io;
use std::time::{Duration, Instant};
use tokio::sync::mpsc;
use tokio_tungstenite::{connect_async, tungstenite::protocol::Message};

// --- Message Structs ---
#[derive(Deserialize, Debug, Clone)]
struct StatusMessage {
    message: String,
}

#[derive(Deserialize, Debug, Clone)]
struct PlaybackChunk {
    #[allow(dead_code)]
    timestamp: u32,
    #[allow(dead_code)]
    text: String,
}

#[derive(Deserialize, Debug, Clone)]
struct PlaybackQueue {
    queue: Vec<PlaybackChunk>,
}

#[derive(Deserialize, Debug, Clone)]
#[serde(tag = "type")]
#[allow(non_camel_case_types)]
enum DaemonMessage {
    INFO(StatusMessage),
    STATUS(StatusMessage),
    ERROR(StatusMessage),
    PLAYBACK_QUEUE(PlaybackQueue),
}

#[derive(Serialize, Debug, Clone)]
#[serde(tag = "type")]
enum CommandToServer {
    StartAudioCapture,
    StopAudioCapture,
}

// --- Enhanced App State ---
struct App {
    logs: Vec<LogEntry>,
    tab_index: usize,
    tabs: Vec<&'static str>,
    is_connected: bool,
    is_capturing_audio: bool,
    gemini_status: ServiceStatus,
    whisper_status: ServiceStatus,
    last_error: Option<String>,
    playback_queue_size: usize,
    connection_attempts: u32,
    uptime: Duration,
    start_time: Instant,
    selected_command: usize,
    show_help: bool,
    daemon_version: String,
}

#[derive(Clone)]
struct LogEntry {
    timestamp: String,
    level: LogLevel,
    message: String,
}

#[derive(Clone, PartialEq)]
enum LogLevel {
    Info,
    Success,
    Warning,
    Error,
    Status,
}

#[derive(Clone, PartialEq)]
enum ServiceStatus {
    NotLoaded,
    Loading,
    Ready,
    Error(String),
}

impl ServiceStatus {
    fn to_display(&self) -> (String, Color) {
        match self {
            ServiceStatus::NotLoaded => ("○ Not Loaded".to_string(), Color::DarkGray),
            ServiceStatus::Loading => ("◐ Loading...".to_string(), Color::Yellow),
            ServiceStatus::Ready => ("● Ready".to_string(), Color::Green),
            ServiceStatus::Error(msg) => (format!("✗ Error: {}", msg), Color::Red),
        }
    }
}

impl App {
    fn new() -> App {
        App {
            logs: Vec::new(),
            tab_index: 0,
            tabs: vec!["📊 Dashboard", "📝 Logs", "⚙️  Commands", "❓ Help"],
            is_connected: false,
            is_capturing_audio: false,
            gemini_status: ServiceStatus::NotLoaded,
            whisper_status: ServiceStatus::NotLoaded,
            last_error: None,
            playback_queue_size: 0,
            connection_attempts: 0,
            uptime: Duration::from_secs(0),
            start_time: Instant::now(),
            selected_command: 0,
            show_help: false,
            daemon_version: "Unknown".to_string(),
        }
    }

    fn add_log(&mut self, level: LogLevel, message: String) {
        let now = chrono::Local::now();
        let timestamp = now.format("%H:%M:%S").to_string();
        
        self.logs.insert(
            0,
            LogEntry {
                timestamp,
                level: level.clone(),
                message: message.clone(),
            },
        );
        
        if level == LogLevel::Error {
            self.last_error = Some(message);
        }
        
        self.logs.truncate(1000);
    }

    fn next_tab(&mut self) {
        self.tab_index = (self.tab_index + 1) % self.tabs.len();
    }

    fn previous_tab(&mut self) {
        self.tab_index = (self.tab_index + self.tabs.len() - 1) % self.tabs.len();
    }

    fn next_command(&mut self) {
        self.selected_command = (self.selected_command + 1) % 4;
    }

    fn previous_command(&mut self) {
        self.selected_command = (self.selected_command + 3) % 4;
    }

    fn update_uptime(&mut self) {
        self.uptime = self.start_time.elapsed();
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    // --- Terminal Setup ---
    enable_raw_mode()?;
    let mut stdout = io::stdout();
    execute!(stdout, EnterAlternateScreen, EnableMouseCapture)?;
    let backend = CrosstermBackend::new(stdout);
    let mut terminal = Terminal::new(backend)?;

    let mut app = App::new();
    app.add_log(LogLevel::Info, "OmaSign Control Hub v1.0.0 initializing...".into());
    app.add_log(LogLevel::Info, "Attempting connection to daemon at ws://localhost:8765...".into());

    // --- WebSocket Connection with Retry ---
    let (ws_stream, _) = match connect_async("ws://localhost:8765").await {
        Ok(stream) => {
            app.is_connected = true;
            app.add_log(LogLevel::Success, "Connected to OmaSign Daemon!".into());
            stream
        }
        Err(e) => {
            app.add_log(LogLevel::Error, format!("Could not connect: {}", e));
            app.add_log(LogLevel::Warning, "Make sure the daemon is running with: make run-daemon".into());
            terminal.draw(|f| ui(f, &mut app))?;
            tokio::time::sleep(tokio::time::Duration::from_secs(5)).await;
            disable_raw_mode()?;
            execute!(
                terminal.backend_mut(),
                LeaveAlternateScreen,
                DisableMouseCapture
            )?;
            terminal.show_cursor()?;
            return Ok(());
        }
    };

    let (mut ws_sender, mut ws_reader) = ws_stream.split();
    let (ui_tx, mut ui_rx) = mpsc::channel::<DaemonMessage>(100);
    let (cmd_tx, mut cmd_rx) = mpsc::channel::<CommandToServer>(100);

    // --- Task for WebSocket reads ---
    tokio::spawn(async move {
        while let Some(Ok(msg)) = ws_reader.next().await {
            if let Message::Text(text) = msg {
                if let Ok(parsed) = serde_json::from_str(&text) {
                    if ui_tx.send(parsed).await.is_err() {
                        break;
                    }
                }
            }
        }
    });

    // --- Task for WebSocket writes ---
    tokio::spawn(async move {
        while let Some(cmd) = cmd_rx.recv().await {
            let cmd_json = serde_json::to_string(&cmd).unwrap();
            if ws_sender.send(Message::Text(cmd_json.into())).await.is_err() {
                break;
            }
        }
    });

    // --- Main UI Loop ---
    let mut last_tick = Instant::now();
    let tick_rate = Duration::from_millis(250);

    loop {
        terminal.draw(|f| ui(f, &mut app))?;

        // Update uptime
        app.update_uptime();

        // Process daemon messages
        while let Ok(msg) = ui_rx.try_recv() {
            match msg {
                DaemonMessage::STATUS(data) => {
                    if data.message.contains("Audio capture started") {
                        app.is_capturing_audio = true;
                        app.add_log(LogLevel::Success, "Audio capture started".into());
                    }
                    if data.message.contains("Audio capture stopped") {
                        app.is_capturing_audio = false;
                        app.add_log(LogLevel::Status, "Audio capture stopped".into());
                    }
                    if data.message.contains("Whisper model loaded") {
                        app.whisper_status = ServiceStatus::Ready;
                        app.add_log(LogLevel::Success, "Whisper model loaded".into());
                    }
                    if data.message.contains("Loading Whisper") {
                        app.whisper_status = ServiceStatus::Loading;
                    }
                    app.add_log(LogLevel::Status, data.message);
                }
                DaemonMessage::INFO(data) => {
                    if data.message.contains("Gemini SDK initialized") || data.message.contains("Gemini") {
                        app.gemini_status = ServiceStatus::Ready;
                        app.add_log(LogLevel::Success, "Gemini AI initialized".into());
                    }
                    if data.message.contains("OmaSign Hub Connected") {
                        app.daemon_version = "v1.0.0".to_string();
                    }
                    app.add_log(LogLevel::Info, data.message);
                }
                DaemonMessage::ERROR(data) => {
                    app.add_log(LogLevel::Error, data.message.clone());
                    if data.message.contains("Whisper") {
                        app.whisper_status = ServiceStatus::Error(data.message.clone());
                    } else if data.message.contains("Gemini") {
                        app.gemini_status = ServiceStatus::Error(data.message.clone());
                    }
                }
                DaemonMessage::PLAYBACK_QUEUE(data) => {
                    app.playback_queue_size = data.queue.len();
                    app.add_log(
                        LogLevel::Info,
                        format!("Playback queue updated: {} chunks", data.queue.len()),
                    );
                }
            }
        }

        // Handle input with timeout
        let timeout = tick_rate
            .checked_sub(last_tick.elapsed())
            .unwrap_or_else(|| Duration::from_secs(0));

        if event::poll(timeout)? {
            if let Event::Key(key) = event::read()? {
                if key.kind == event::KeyEventKind::Press {
                    match key.code {
                        KeyCode::Char('q') | KeyCode::Esc => break,
                        KeyCode::Right | KeyCode::Tab => app.next_tab(),
                        KeyCode::Left => app.previous_tab(),
                        KeyCode::Char('h') => app.show_help = !app.show_help,
                        KeyCode::Down | KeyCode::Char('j') => {
                            if app.tab_index == 2 {
                                app.next_command();
                            }
                        }
                        KeyCode::Up | KeyCode::Char('k') => {
                            if app.tab_index == 2 {
                                app.previous_command();
                            }
                        }
                        KeyCode::Enter | KeyCode::Char(' ') => {
                            if app.tab_index == 2 {
                                let cmd = match app.selected_command {
                                    0 => Some(CommandToServer::StartAudioCapture),
                                    1 => Some(CommandToServer::StopAudioCapture),
                                    _ => None,
                                };
                                if let Some(command) = cmd {
                                    let _ = cmd_tx.send(command).await;
                                }
                            }
                        }
                        KeyCode::Char('a') if key.modifiers.contains(KeyModifiers::CONTROL) => {
                            let _ = cmd_tx.send(CommandToServer::StartAudioCapture).await;
                        }
                        KeyCode::Char('s') if key.modifiers.contains(KeyModifiers::CONTROL) => {
                            let _ = cmd_tx.send(CommandToServer::StopAudioCapture).await;
                        }
                        KeyCode::Char(c) if ('1'..='4').contains(&c) => {
                            app.tab_index = (c as usize) - ('1' as usize);
                        }
                        _ => {}
                    }
                }
            }
        }

        if last_tick.elapsed() >= tick_rate {
            last_tick = Instant::now();
        }
    }

    // --- Restore Terminal ---
    disable_raw_mode()?;
    execute!(
        terminal.backend_mut(),
        LeaveAlternateScreen,
        DisableMouseCapture
    )?;
    terminal.show_cursor()?;
    Ok(())
}

fn ui(f: &mut Frame, app: &mut App) {
    let main_layout = Layout::default()
        .direction(Direction::Vertical)
        .constraints([Constraint::Length(3), Constraint::Min(0)])
        .split(f.area());

    // Header with tabs
    let tabs = Tabs::new(app.tabs.iter().map(|t| Line::from(*t)).collect::<Vec<_>>())
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(Span::styled(
                    " 🎯 OmaSign Control Hub ",
                    Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD),
                ))
                .border_style(Style::default().fg(Color::Cyan)),
        )
        .select(app.tab_index)
        .highlight_style(
            Style::default()
                .fg(Color::Black)
                .bg(Color::Cyan)
                .add_modifier(Modifier::BOLD),
        );
    f.render_widget(tabs, main_layout[0]);

    // Content area
    match app.tab_index {
        0 => render_dashboard(f, app, main_layout[1]),
        1 => render_logs_tab(f, app, main_layout[1]),
        2 => render_commands_tab(f, app, main_layout[1]),
        3 => render_help_tab(f, app, main_layout[1]),
        _ => {}
    }
}

fn render_dashboard(f: &mut Frame, app: &App, area: Rect) {
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Length(7),  // Status overview
            Constraint::Length(6),  // Services
            Constraint::Min(5),     // Quick stats
        ])
        .split(area);

    // Connection Status Panel
    let conn_status = if app.is_connected {
        ("● ONLINE", Color::Green)
    } else {
        ("○ OFFLINE", Color::Red)
    };

    let uptime_secs = app.uptime.as_secs();
    let uptime_str = format!(
        "{}h {}m {}s",
        uptime_secs / 3600,
        (uptime_secs % 3600) / 60,
        uptime_secs % 60
    );

    let status_text = vec![
        Line::from(""),
        Line::from(vec![
            Span::styled("  Connection: ", Style::default().fg(Color::Gray)),
            Span::styled(conn_status.0, Style::default().fg(conn_status.1).add_modifier(Modifier::BOLD)),
        ]),
        Line::from(vec![
            Span::styled("  Daemon:     ", Style::default().fg(Color::Gray)),
            Span::styled(&app.daemon_version, Style::default().fg(Color::Yellow)),
        ]),
        Line::from(vec![
            Span::styled("  Uptime:     ", Style::default().fg(Color::Gray)),
            Span::styled(&uptime_str, Style::default().fg(Color::Cyan)),
        ]),
        Line::from(""),
    ];

    let status_block = Paragraph::new(status_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" System Status ")
                .border_style(Style::default().fg(Color::Green)),
        )
        .alignment(Alignment::Left);
    f.render_widget(status_block, chunks[0]);

    // Services Status
    let (gemini_text, gemini_color) = app.gemini_status.to_display();
    let (whisper_text, whisper_color) = app.whisper_status.to_display();

    let services_text = vec![
        Line::from(""),
        Line::from(vec![
            Span::styled("  Gemini AI:  ", Style::default().fg(Color::Gray)),
            Span::styled(&gemini_text, Style::default().fg(gemini_color)),
        ]),
        Line::from(vec![
            Span::styled("  Whisper STT:", Style::default().fg(Color::Gray)),
            Span::styled(&whisper_text, Style::default().fg(whisper_color)),
        ]),
        Line::from(""),
    ];

    let services_block = Paragraph::new(services_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" AI Services ")
                .border_style(Style::default().fg(Color::Yellow)),
        );
    f.render_widget(services_block, chunks[1]);

    // Quick Stats
    let audio_status = if app.is_capturing_audio {
        ("🎤 CAPTURING", Color::Green)
    } else {
        ("🎤 Ready", Color::Gray)
    };

    let stats_text = vec![
        Line::from(""),
        Line::from(vec![
            Span::styled("  Audio Capture:   ", Style::default().fg(Color::Gray)),
            Span::styled(audio_status.0, Style::default().fg(audio_status.1).add_modifier(Modifier::BOLD)),
        ]),
        Line::from(vec![
            Span::styled("  Playback Queue:  ", Style::default().fg(Color::Gray)),
            Span::styled(
                format!("{} chunks", app.playback_queue_size),
                Style::default().fg(Color::Cyan),
            ),
        ]),
    ];

    let stats_block = Paragraph::new(stats_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Activity ")
                .border_style(Style::default().fg(Color::Magenta)),
        );
    f.render_widget(stats_block, chunks[2]);
}

fn render_logs_tab(f: &mut Frame, app: &App, area: Rect) {
    let log_items: Vec<ListItem> = app
        .logs
        .iter()
        .map(|entry| {
            let (icon, color) = match entry.level {
                LogLevel::Success => ("✓", Color::Green),
                LogLevel::Error => ("✗", Color::Red),
                LogLevel::Warning => ("⚠", Color::Yellow),
                LogLevel::Status => ("⏳", Color::Cyan),
                LogLevel::Info => ("ℹ", Color::Blue),
            };

            let line = Line::from(vec![
                Span::styled(
                    format!("[{}] ", entry.timestamp),
                    Style::default().fg(Color::DarkGray),
                ),
                Span::styled(format!("{} ", icon), Style::default().fg(color)),
                Span::styled(&entry.message, Style::default().fg(Color::White)),
            ]);

            ListItem::new(line)
        })
        .collect();

    let logs_list = List::new(log_items).block(
        Block::default()
            .borders(Borders::ALL)
            .title(" Real-time Event Log ")
            .border_style(Style::default().fg(Color::Cyan)),
    );

    f.render_widget(logs_list, area);
}

fn render_commands_tab(f: &mut Frame, app: &App, area: Rect) {
    let commands = vec![
        ("Start Audio Capture", "Begin capturing system audio for translation", app.is_capturing_audio),
        ("Stop Audio Capture", "Stop audio capture", !app.is_capturing_audio),
        ("Launch Scripts Folder", "Open scripts directory in file manager", true),
        ("Restart Services", "Restart all OmaSign services", true),
    ];

    let command_items: Vec<ListItem> = commands
        .iter()
        .enumerate()
        .map(|(i, (name, desc, enabled))| {
            let is_selected = i == app.selected_command;
            let style = if is_selected {
                Style::default()
                    .bg(Color::Cyan)
                    .fg(Color::Black)
                    .add_modifier(Modifier::BOLD)
            } else if *enabled {
                Style::default().fg(Color::White)
            } else {
                Style::default().fg(Color::DarkGray)
            };

            let indicator = if is_selected { "▶ " } else { "  " };
            let enabled_marker = if *enabled { "" } else { " (disabled)" };

            let line = Line::from(vec![
                Span::styled(indicator, style),
                Span::styled(format!("{}{}", name, enabled_marker), style),
            ]);

            ListItem::new(vec![
                line,
                Line::from(Span::styled(
                    format!("    {}", desc),
                    Style::default().fg(Color::DarkGray),
                )),
                Line::from(""),
            ])
        })
        .collect();

    let commands_list = List::new(command_items).block(
        Block::default()
            .borders(Borders::ALL)
            .title(" Command Center ")
            .title_alignment(Alignment::Left)
            .border_style(Style::default().fg(Color::Green)),
    );

    f.render_widget(commands_list, area);
}

fn render_help_tab(f: &mut Frame, _app: &App, area: Rect) {
    let help_text = vec![
        Line::from(""),
        Line::from(Span::styled("  NAVIGATION", Style::default().fg(Color::Cyan).add_modifier(Modifier::BOLD))),
        Line::from("  ←/→, Tab       Navigate tabs"),
        Line::from("  1-4            Jump to specific tab"),
        Line::from("  ↑/↓, j/k       Navigate commands (Commands tab)"),
        Line::from("  Enter, Space   Execute selected command"),
        Line::from(""),
        Line::from(Span::styled("  QUICK ACTIONS", Style::default().fg(Color::Yellow).add_modifier(Modifier::BOLD))),
        Line::from("  Ctrl+A         Start audio capture"),
        Line::from("  Ctrl+S         Stop audio capture"),
        Line::from("  h              Toggle this help"),
        Line::from("  q, Esc         Quit application"),
        Line::from(""),
        Line::from(Span::styled("  SYSTEM KEYBINDS", Style::default().fg(Color::Green).add_modifier(Modifier::BOLD))),
        Line::from("  Super+;        Toggle Signer UI"),
        Line::from("  Super+Alt+A    Translate System Audio"),
        Line::from("  Super+Alt+T    Translate Selected Text"),
        Line::from("  Super+Alt+V    Visual Command Mode"),
        Line::from(""),
        Line::from(Span::styled("  ABOUT", Style::default().fg(Color::Magenta).add_modifier(Modifier::BOLD))),
        Line::from("  OmaSign Control Hub v1.0.0"),
        Line::from("  Real-time sign language translation system"),
        Line::from("  Built for Omarchy (Arch + Hyprland)"),
        Line::from(""),
    ];

    let help_block = Paragraph::new(help_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Help & Keybindings ")
                .border_style(Style::default().fg(Color::Magenta)),
        )
        .wrap(Wrap { trim: true });

    f.render_widget(help_block, area);
}
