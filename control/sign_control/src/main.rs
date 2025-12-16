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
    widgets::{Block, Borders, Clear, List, ListItem, Paragraph, Tabs, Wrap},
    Frame, Terminal,
};
use serde::{Deserialize, Serialize};
use std::fs;
use std::io;
use std::path::PathBuf;
use std::time::{Duration, Instant};
use tokio::sync::mpsc;
use tokio_tungstenite::{connect_async, tungstenite::protocol::Message};

// --- Theme Colors (Omarchy Gold Rush) ---
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ThemeColors {
    pub main_bg: String,
    pub main_fg: String,
    pub title: String,
    pub hi_fg: String,
    pub selected_bg: String,
    pub selected_fg: String,
    pub inactive_fg: String,
    pub border: String,
    pub border_active: String,
}

impl Default for ThemeColors {
    fn default() -> Self {
        // Omarchy Gold Rush theme
        Self {
            main_bg: "#121212".to_string(),
            main_fg: "#D9D9D9".to_string(),
            title: "#C9A227".to_string(),
            hi_fg: "#FAD643".to_string(),
            selected_bg: "#926C15".to_string(),
            selected_fg: "#D9D9D9".to_string(),
            inactive_fg: "#76520E".to_string(),
            border: "#B69121".to_string(),
            border_active: "#FAD643".to_string(),
        }
    }
}

impl ThemeColors {
    fn parse_hex(hex: &str) -> Color {
        let hex = hex.trim_start_matches('#');
        if hex.len() == 6 {
            if let (Ok(r), Ok(g), Ok(b)) = (
                u8::from_str_radix(&hex[0..2], 16),
                u8::from_str_radix(&hex[2..4], 16),
                u8::from_str_radix(&hex[4..6], 16),
            ) {
                return Color::Rgb(r, g, b);
            }
        }
        Color::White
    }

    pub fn main_fg(&self) -> Color {
        Self::parse_hex(&self.main_fg)
    }

    pub fn title(&self) -> Color {
        Self::parse_hex(&self.title)
    }

    pub fn hi_fg(&self) -> Color {
        Self::parse_hex(&self.hi_fg)
    }

    pub fn selected_bg(&self) -> Color {
        Self::parse_hex(&self.selected_bg)
    }

    pub fn selected_fg(&self) -> Color {
        Self::parse_hex(&self.selected_fg)
    }

    pub fn inactive_fg(&self) -> Color {
        Self::parse_hex(&self.inactive_fg)
    }

    pub fn border(&self) -> Color {
        Self::parse_hex(&self.border)
    }

    pub fn border_active(&self) -> Color {
        Self::parse_hex(&self.border_active)
    }
}

// --- Configuration ---
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct OmaSignConfig {
    #[serde(default)]
    pub theme: ThemeColors,
    #[serde(default = "default_live_only")]
    pub live_only: bool,
    #[serde(default = "default_use_gemini")]
    pub use_gemini: bool,
    #[serde(default)]
    pub waybar_border_color: Option<String>,
}

fn default_live_only() -> bool {
    true // Live is the default as requested
}

fn default_use_gemini() -> bool {
    true // Hybrid mode by default
}

impl Default for OmaSignConfig {
    fn default() -> Self {
        Self {
            theme: ThemeColors::default(),
            live_only: default_live_only(),
            use_gemini: default_use_gemini(),
            waybar_border_color: None,
        }
    }
}

impl OmaSignConfig {
    pub fn config_path() -> PathBuf {
        let config_dir = dirs::config_dir()
            .unwrap_or_else(|| PathBuf::from("~/.config"))
            .join("omasign");
        config_dir.join("config.toml")
    }

    pub fn load() -> Self {
        let path = Self::config_path();
        if path.exists() {
            match fs::read_to_string(&path) {
                Ok(content) => match toml::from_str(&content) {
                    Ok(config) => {
                        println!("✓ Loaded config from {:?}", path);
                        return config;
                    }
                    Err(e) => {
                        eprintln!("⚠ Failed to parse config: {}", e);
                    }
                },
                Err(e) => {
                    eprintln!("⚠ Failed to read config: {}", e);
                }
            }
        }
        Self::default()
    }

    pub fn save(&self) -> Result<(), Box<dyn std::error::Error>> {
        let path = Self::config_path();
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let content = toml::to_string_pretty(self)?;
        fs::write(&path, content)?;
        println!("✓ Saved config to {:?}", path);
        Ok(())
    }

    pub fn update_waybar_style(&self) -> Result<(), Box<dyn std::error::Error>> {
        // Update the omasign-specific style if it exists
        let omasign_style = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .and_then(|p| p.parent())
            .map(|p| p.join("configs/waybar/style.css"));

        let border_color = self
            .waybar_border_color
            .as_ref()
            .unwrap_or(&self.theme.border);

        // Generate waybar CSS snippet
        let css = format!(
            r#"#custom-omasign-captions {{
  background-color: @background;
  color: {};
  border-radius: 16px;
  padding: 0 10px;
  margin: 5px 0;
  margin-left: 8px;
  border: solid 2px;
  border-color: {};
}}
"#,
            self.theme.title, border_color
        );

        // Update the omasign-specific style file
        if let Some(path) = omasign_style {
            if path.exists() {
                fs::write(&path, &css)?;
                println!("✓ Updated waybar style at {:?}", path);
            }
        }

        Ok(())
    }
}

// --- Message Structs ---
#[derive(Deserialize, Debug, Clone)]
struct StatusMessage {
    message: String,
}

#[derive(Deserialize, Debug, Clone)]
struct PlaybackChunk {
    #[allow(dead_code)]
    timestamp: u32,
    text: String,
}

#[derive(Deserialize, Debug, Clone)]
struct PlaybackQueue {
    queue: Vec<PlaybackChunk>,
}

#[derive(Deserialize, Debug, Clone)]
struct TranscriptData {
    transcript: String,
    title: Option<String>,
}

#[derive(Deserialize, Debug, Clone)]
struct ConfigUpdate {
    live_only: Option<bool>,
    use_gemini: Option<bool>,
}

#[derive(Deserialize, Debug, Clone)]
#[serde(tag = "type")]
#[allow(non_camel_case_types)]
enum DaemonMessage {
    INFO(StatusMessage),
    STATUS(StatusMessage),
    ERROR(StatusMessage),
    PLAYBACK_QUEUE(PlaybackQueue),
    PLAYBACK_APPEND(PlaybackQueue),
    TRANSCRIPT_UPDATE(TranscriptData),
    CONFIG_SYNC(ConfigUpdate),
}

#[derive(Serialize, Debug, Clone)]
#[serde(tag = "type")]
#[allow(dead_code)]
enum CommandToServer {
    StartAudioCapture,
    StopAudioCapture,
    SetLiveOnly { enabled: bool },
    SetUseGemini { enabled: bool },
    RequestTranscript,
    ClearTranscript,
}

// --- Transcript Entry ---
#[derive(Clone)]
struct TranscriptEntry {
    timestamp: String,
    text: String,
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
    #[allow(dead_code)]
    last_error: Option<String>,
    playback_queue_size: usize,
    uptime: Duration,
    start_time: Instant,
    selected_command: usize,
    #[allow(dead_code)]
    show_help: bool,
    daemon_version: String,
    // New fields
    config: OmaSignConfig,
    transcript: Vec<TranscriptEntry>,
    transcript_scroll: usize,
    transcript_search: String,
    current_media_title: Option<String>,
    settings_selected: usize,
    // Status message with auto-clear (temporary toast)
    status_message: Option<String>,
    status_message_time: Option<Instant>,
    // Search input mode
    search_mode: bool,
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
    fn to_display(&self, theme: &ThemeColors) -> (String, Color) {
        match self {
            ServiceStatus::NotLoaded => ("○ Not Loaded".to_string(), theme.inactive_fg()),
            ServiceStatus::Loading => ("◐ Loading...".to_string(), ThemeColors::parse_hex("#DBB42C")),
            ServiceStatus::Ready => ("● Ready".to_string(), Color::Green),
            ServiceStatus::Error(msg) => (format!("✗ Error: {}", msg), Color::Red),
        }
    }
}

impl App {
    fn new(config: OmaSignConfig) -> App {
        App {
            logs: Vec::new(),
            tab_index: 0,
            tabs: vec!["Dashboard", "Logs", "Commands", "Transcript", "Settings", "Help"],
            is_connected: false,
            is_capturing_audio: false,
            gemini_status: ServiceStatus::NotLoaded,
            whisper_status: ServiceStatus::NotLoaded,
            last_error: None,
            playback_queue_size: 0,
            uptime: Duration::from_secs(0),
            start_time: Instant::now(),
            selected_command: 0,
            show_help: false,
            daemon_version: "Unknown".to_string(),
            config,
            transcript: Vec::new(),
            transcript_scroll: 0,
            transcript_search: String::new(),
            current_media_title: None,
            settings_selected: 0,
            status_message: None,
            status_message_time: None,
            search_mode: false,
        }
    }

    fn add_log(&mut self, level: LogLevel, message: String) {
        let now = chrono::Local::now();
        let timestamp = now.format("%H:%M:%S").to_string();

        // Truncate message if too long to prevent overflow
        let truncated_message = if message.len() > 100 {
            format!("{}...", &message[..97])
        } else {
            message.clone()
        };

        self.logs.insert(
            0,
            LogEntry {
                timestamp,
                level: level.clone(),
                message: truncated_message,
            },
        );

        if level == LogLevel::Error {
            self.last_error = Some(message);
        }

        self.logs.truncate(1000);
    }

    /// Set a temporary status message that auto-clears after 3 seconds
    fn set_status(&mut self, message: String) {
        self.status_message = Some(message);
        self.status_message_time = Some(Instant::now());
    }

    /// Clear expired status messages (called in update loop)
    fn clear_expired_status(&mut self) {
        if let Some(time) = self.status_message_time {
            if time.elapsed() > Duration::from_secs(3) {
                self.status_message = None;
                self.status_message_time = None;
            }
        }
    }

    fn add_transcript(&mut self, text: String) {
        let now = chrono::Local::now();
        let timestamp = now.format("%H:%M:%S").to_string();
        self.transcript.push(TranscriptEntry { timestamp, text });
        // Keep last 500 entries
        if self.transcript.len() > 500 {
            self.transcript.remove(0);
        }
    }

    fn next_tab(&mut self) {
        self.tab_index = (self.tab_index + 1) % self.tabs.len();
    }

    fn previous_tab(&mut self) {
        self.tab_index = (self.tab_index + self.tabs.len() - 1) % self.tabs.len();
    }

    fn next_command(&mut self) {
        match self.tab_index {
            2 => {  // Commands tab
                self.selected_command = (self.selected_command + 1) % 4;
            }
            4 => {  // Settings tab
                self.settings_selected = (self.settings_selected + 1) % 3;
            }
            _ => {}
        }
    }

    fn previous_command(&mut self) {
        match self.tab_index {
            2 => {  // Commands tab
                self.selected_command = (self.selected_command + 3) % 4;
            }
            4 => {  // Settings tab
                self.settings_selected = (self.settings_selected + 2) % 3;
            }
            _ => {}
        }
    }

    fn update_uptime(&mut self) {
        self.uptime = self.start_time.elapsed();
    }

    fn get_filtered_transcript(&self) -> Vec<&TranscriptEntry> {
        if self.transcript_search.is_empty() {
            self.transcript.iter().collect()
        } else {
            let search_lower = self.transcript_search.to_lowercase();
            self.transcript
                .iter()
                .filter(|e| e.text.to_lowercase().contains(&search_lower))
                .collect()
        }
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    // Load configuration
    let config = OmaSignConfig::load();

    // --- Terminal Setup ---
    enable_raw_mode()?;
    let mut stdout = io::stdout();
    execute!(stdout, EnterAlternateScreen, EnableMouseCapture)?;
    let backend = CrosstermBackend::new(stdout);
    let mut terminal = Terminal::new(backend)?;

    let mut app = App::new(config);
    app.add_log(LogLevel::Info, "OmaSign Control Hub v1.1.0 initializing...".into());
    app.add_log(LogLevel::Info, format!("Config: live_only={}, use_gemini={}", app.config.live_only, app.config.use_gemini));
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

    // Send initial config to daemon
    let initial_config = serde_json::json!({
        "type": "CONFIG_UPDATE",
        "live_only": app.config.live_only,
        "use_gemini": app.config.use_gemini
    });
    let _ = ws_sender.send(Message::Text(initial_config.to_string().into())).await;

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
        
        // Clear expired status messages
        app.clear_expired_status();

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
                    if data.message.contains("Gemini SDK initialized") || data.message.contains("Gemini") && data.message.contains("initialized") {
                        app.gemini_status = ServiceStatus::Ready;
                        app.add_log(LogLevel::Success, "Gemini AI initialized".into());
                    }
                    if data.message.contains("OmaSign Hub Connected") {
                        app.daemon_version = "v1.1.0".to_string();
                    }
                    // Check for media title info
                    if data.message.contains("Detected:") {
                        if let Some(title) = data.message.split("Detected:").nth(1) {
                            app.current_media_title = Some(title.trim().to_string());
                        }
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
                    // Add chunks to transcript
                    for chunk in &data.queue {
                        app.add_transcript(chunk.text.clone());
                    }
                    app.add_log(
                        LogLevel::Info,
                        format!("Playback queue updated: {} chunks", data.queue.len()),
                    );
                }
                DaemonMessage::PLAYBACK_APPEND(data) => {
                    app.playback_queue_size += data.queue.len();
                    // Add chunks to transcript
                    for chunk in &data.queue {
                        app.add_transcript(chunk.text.clone());
                    }
                }
                DaemonMessage::TRANSCRIPT_UPDATE(data) => {
                    if let Some(title) = data.title {
                        app.current_media_title = Some(title);
                    }
                    app.add_transcript(data.transcript);
                }
                DaemonMessage::CONFIG_SYNC(data) => {
                    if let Some(live_only) = data.live_only {
                        app.config.live_only = live_only;
                    }
                    if let Some(use_gemini) = data.use_gemini {
                        app.config.use_gemini = use_gemini;
                    }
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
                    // Search mode input handling
                    if app.search_mode {
                        match key.code {
                            KeyCode::Esc => {
                                // Exit search mode, clear search
                                app.search_mode = false;
                                app.transcript_search.clear();
                                app.transcript_scroll = 0;
                            }
                            KeyCode::Enter => {
                                // Exit search mode, keep search filter
                                app.search_mode = false;
                                app.transcript_scroll = 0;
                            }
                            KeyCode::Backspace => {
                                // Remove last character from search
                                app.transcript_search.pop();
                                app.transcript_scroll = 0;
                            }
                            KeyCode::Char(c) => {
                                // Add character to search
                                app.transcript_search.push(c);
                                app.transcript_scroll = 0;
                            }
                            _ => {}
                        }
                        continue; // Skip normal input handling while in search mode
                    }
                    
                    // Normal input handling
                    match key.code {
                        KeyCode::Char('q') | KeyCode::Esc => {
                            // If there's an active search, clear it first
                            if app.tab_index == 3 && !app.transcript_search.is_empty() {
                                app.transcript_search.clear();
                                app.transcript_scroll = 0;
                            } else {
                                break;
                            }
                        }
                        KeyCode::Right | KeyCode::Tab => app.next_tab(),
                        KeyCode::Left => app.previous_tab(),
                        KeyCode::Char('h') => app.show_help = !app.show_help,
                        KeyCode::Down | KeyCode::Char('j') => {
                            if app.tab_index == 2 || app.tab_index == 4 {
                                app.next_command();
                            } else if app.tab_index == 3 {
                                // Transcript scroll
                                let filtered = app.get_filtered_transcript();
                                if app.transcript_scroll < filtered.len().saturating_sub(1) {
                                    app.transcript_scroll += 1;
                                }
                            }
                        }
                        KeyCode::Up | KeyCode::Char('k') => {
                            if app.tab_index == 2 || app.tab_index == 4 {
                                app.previous_command();
                            } else if app.tab_index == 3 {
                                // Transcript scroll
                                if app.transcript_scroll > 0 {
                                    app.transcript_scroll -= 1;
                                }
                            }
                        }
                        KeyCode::Enter | KeyCode::Char(' ') => {
                            if app.tab_index == 2 {
                                // Commands tab
                                let cmd = match app.selected_command {
                                    0 => Some(CommandToServer::StartAudioCapture),
                                    1 => Some(CommandToServer::StopAudioCapture),
                                    2 => {
                                        // Launch scripts folder
                                        let _ = std::process::Command::new("xdg-open")
                                            .arg(format!("{}/scripts", env!("CARGO_MANIFEST_DIR").replace("/control/sign_control", "")))
                                            .spawn();
                                        None
                                    }
                                    3 => {
                                        // Restart services - just log for now
                                        app.add_log(LogLevel::Info, "Restart services: Not implemented yet".into());
                                        None
                                    }
                                    _ => None,
                                };
                                if let Some(command) = cmd {
                                    let _ = cmd_tx.send(command).await;
                                }
                            } else if app.tab_index == 4 {
                                // Settings tab
                                match app.settings_selected {
                                    0 => {
                                        // Toggle live-only mode
                                        app.config.live_only = !app.config.live_only;
                                        let _ = cmd_tx.send(CommandToServer::SetLiveOnly { 
                                            enabled: app.config.live_only 
                                        }).await;
                                        let _ = app.config.save();
                                        app.set_status(format!("Live-only: {}", if app.config.live_only { "ON" } else { "OFF" }));
                                    }
                                    1 => {
                                        // Toggle Gemini (hybrid mode)
                                        app.config.use_gemini = !app.config.use_gemini;
                                        let _ = cmd_tx.send(CommandToServer::SetUseGemini { 
                                            enabled: app.config.use_gemini 
                                        }).await;
                                        let _ = app.config.save();
                                        app.set_status(format!("Gemini: {}", if app.config.use_gemini { "ON" } else { "OFF" }));
                                    }
                                    2 => {
                                        // Save and apply theme
                                        let _ = app.config.save();
                                        let _ = app.config.update_waybar_style();
                                        app.set_status("Theme saved!".into());
                                    }
                                    _ => {}
                                }
                            }
                        }
                        KeyCode::Char('/') => {
                            // Enter search mode for transcript
                            if app.tab_index == 3 {
                                app.search_mode = true;
                                app.transcript_search.clear();
                            }
                        }
                        KeyCode::Char('c') if key.modifiers.contains(KeyModifiers::CONTROL) => {
                            // Clear transcript
                            if app.tab_index == 3 {
                                app.transcript.clear();
                                let _ = cmd_tx.send(CommandToServer::ClearTranscript).await;
                                app.add_log(LogLevel::Info, "Transcript cleared".into());
                            }
                        }
                        KeyCode::Char('a') if key.modifiers.contains(KeyModifiers::CONTROL) => {
                            let _ = cmd_tx.send(CommandToServer::StartAudioCapture).await;
                        }
                        KeyCode::Char('s') if key.modifiers.contains(KeyModifiers::CONTROL) => {
                            let _ = cmd_tx.send(CommandToServer::StopAudioCapture).await;
                        }
                        KeyCode::Char(c) if ('1'..='6').contains(&c) => {
                            app.tab_index = (c as usize) - ('1' as usize);
                            app.selected_command = 0;
                            if app.tab_index == 4 {
                                app.settings_selected = 0;
                            }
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

    // Save config on exit
    let _ = app.config.save();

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
    let theme = &app.config.theme;
    
    // Check if we need a status bar (temporary messages)
    let has_status = app.status_message.is_some();
    
    let main_layout = if has_status {
        Layout::default()
            .direction(Direction::Vertical)
            .constraints([Constraint::Length(3), Constraint::Min(0), Constraint::Length(3)])
            .split(f.area())
    } else {
        Layout::default()
            .direction(Direction::Vertical)
            .constraints([Constraint::Length(3), Constraint::Min(0)])
            .split(f.area())
    };

    // Header with tabs
    let tab_titles: Vec<Line> = app.tabs.iter().enumerate().map(|(i, t)| {
        let icon = match i {
            0 => "󰕮 ",  // Dashboard
            1 => " ",  // Logs  
            2 => " ",  // Commands
            3 => " ",  // Transcript
            4 => " ",  // Settings
            5 => " ",  // Help
            _ => "",
        };
        Line::from(format!("{}{}", icon, t))
    }).collect();

    let tabs = Tabs::new(tab_titles)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(Span::styled(
                    " OmaSign Control Hub ",
                    Style::default().fg(theme.title()).add_modifier(Modifier::BOLD),
                ))
                .border_style(Style::default().fg(theme.border())),
        )
        .select(app.tab_index)
        .highlight_style(
            Style::default()
                .fg(theme.selected_fg())
                .bg(theme.selected_bg())
                .add_modifier(Modifier::BOLD),
        );
    f.render_widget(tabs, main_layout[0]);

    // Clear the content area before rendering to prevent artifacts
    f.render_widget(Clear, main_layout[1]);

    // Content area
    match app.tab_index {
        0 => render_dashboard(f, app, main_layout[1]),
        1 => render_logs_tab(f, app, main_layout[1]),
        2 => render_commands_tab(f, app, main_layout[1]),
        3 => render_transcript_tab(f, app, main_layout[1]),
        4 => render_settings_tab(f, app, main_layout[1]),
        5 => render_help_tab(f, app, main_layout[1]),
        _ => {}
    }
    
    // Global status bar (if there's a message)
    if has_status {
        let status_text = vec![Line::from(vec![
            Span::styled("  ✓ ", Style::default().fg(Color::Green)),
            Span::styled(
                app.status_message.as_ref().unwrap().as_str(), 
                Style::default().fg(theme.hi_fg())
            ),
        ])];
        
        let status_bar = Paragraph::new(status_text)
            .block(
                Block::default()
                    .borders(Borders::ALL)
                    .border_style(Style::default().fg(theme.border())),
            );
        
        f.render_widget(status_bar, main_layout[2]);
    }
}

fn render_dashboard(f: &mut Frame, app: &App, area: Rect) {
    let theme = &app.config.theme;
    
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([
            Constraint::Length(7),  // Status overview
            Constraint::Length(6),  // Services
            Constraint::Length(5),  // Mode info
            Constraint::Min(4),     // Quick stats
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
            Span::styled("  Connection: ", Style::default().fg(theme.inactive_fg())),
            Span::styled(conn_status.0, Style::default().fg(conn_status.1).add_modifier(Modifier::BOLD)),
        ]),
        Line::from(vec![
            Span::styled("  Daemon:     ", Style::default().fg(theme.inactive_fg())),
            Span::styled(&app.daemon_version, Style::default().fg(theme.hi_fg())),
        ]),
        Line::from(vec![
            Span::styled("  Uptime:     ", Style::default().fg(theme.inactive_fg())),
            Span::styled(&uptime_str, Style::default().fg(theme.title())),
        ]),
        Line::from(""),
    ];

    let status_block = Paragraph::new(status_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" System Status ")
                .border_style(Style::default().fg(theme.border())),
        )
        .alignment(Alignment::Left);
    f.render_widget(status_block, chunks[0]);

    // Services Status
    let (gemini_text, gemini_color) = app.gemini_status.to_display(theme);
    let (whisper_text, whisper_color) = app.whisper_status.to_display(theme);

    let services_text = vec![
        Line::from(""),
        Line::from(vec![
            Span::styled("  Gemini AI:  ", Style::default().fg(theme.inactive_fg())),
            Span::styled(&gemini_text, Style::default().fg(gemini_color)),
        ]),
        Line::from(vec![
            Span::styled("  Whisper STT:", Style::default().fg(theme.inactive_fg())),
            Span::styled(&whisper_text, Style::default().fg(whisper_color)),
        ]),
        Line::from(""),
    ];

    let services_block = Paragraph::new(services_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" AI Services ")
                .border_style(Style::default().fg(theme.border())),
        );
    f.render_widget(services_block, chunks[1]);

    // Mode info
    let mode_str = if app.config.live_only { "Live Only" } else { "Hybrid (ytdlp enabled)" };
    let ai_str = if app.config.use_gemini { "Gemini STT (fast)" } else { "Whisper STT (local)" };
    
    let mode_text = vec![
        Line::from(""),
        Line::from(vec![
            Span::styled("  Audio Mode: ", Style::default().fg(theme.inactive_fg())),
            Span::styled(mode_str, Style::default().fg(theme.hi_fg())),
        ]),
        Line::from(vec![
            Span::styled("  AI Mode:    ", Style::default().fg(theme.inactive_fg())),
            Span::styled(ai_str, Style::default().fg(theme.hi_fg())),
        ]),
    ];

    let mode_block = Paragraph::new(mode_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Current Mode ")
                .border_style(Style::default().fg(theme.border())),
        );
    f.render_widget(mode_block, chunks[2]);

    // Quick Stats
    let audio_status = if app.is_capturing_audio {
        ("󰍬 CAPTURING", Color::Green)
    } else {
        ("󰍭 Ready", theme.inactive_fg())
    };

    let media_title = app.current_media_title.as_deref().unwrap_or("None");

    let stats_text = vec![
        Line::from(""),
        Line::from(vec![
            Span::styled("  Audio:      ", Style::default().fg(theme.inactive_fg())),
            Span::styled(audio_status.0, Style::default().fg(audio_status.1).add_modifier(Modifier::BOLD)),
        ]),
        Line::from(vec![
            Span::styled("  Queue:      ", Style::default().fg(theme.inactive_fg())),
            Span::styled(
                format!("{} chunks", app.playback_queue_size),
                Style::default().fg(theme.title()),
            ),
        ]),
        Line::from(vec![
            Span::styled("  Media:      ", Style::default().fg(theme.inactive_fg())),
            Span::styled(
                if media_title.len() > 30 { format!("{}...", &media_title[..30]) } else { media_title.to_string() },
                Style::default().fg(theme.main_fg()),
            ),
        ]),
    ];

    let stats_block = Paragraph::new(stats_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Activity ")
                .border_style(Style::default().fg(theme.border())),
        );
    f.render_widget(stats_block, chunks[3]);
}

fn render_logs_tab(f: &mut Frame, app: &App, area: Rect) {
    let theme = &app.config.theme;
    
    let log_items: Vec<ListItem> = app
        .logs
        .iter()
        .map(|entry| {
            let (icon, color) = match entry.level {
                LogLevel::Success => ("✓", Color::Green),
                LogLevel::Error => ("✗", Color::Red),
                LogLevel::Warning => ("⚠", ThemeColors::parse_hex("#DBB42C")),
                LogLevel::Status => ("◐", theme.title()),
                LogLevel::Info => ("ℹ", theme.hi_fg()),
            };

            let line = Line::from(vec![
                Span::styled(
                    format!("[{}] ", entry.timestamp),
                    Style::default().fg(theme.inactive_fg()),
                ),
                Span::styled(format!("{} ", icon), Style::default().fg(color)),
                Span::styled(&entry.message, Style::default().fg(theme.main_fg())),
            ]);

            ListItem::new(line)
        })
        .collect();

    let logs_list = List::new(log_items).block(
        Block::default()
            .borders(Borders::ALL)
            .title(" Real-time Event Log ")
            .border_style(Style::default().fg(theme.border())),
    );

    f.render_widget(logs_list, area);
}

fn render_commands_tab(f: &mut Frame, app: &App, area: Rect) {
    let theme = &app.config.theme;
    
    let commands = vec![
        ("Start Audio Capture", "Begin capturing system audio for translation", !app.is_capturing_audio),
        ("Stop Audio Capture", "Stop audio capture", app.is_capturing_audio),
        ("Open Scripts Folder", "Open scripts directory in file manager", true),
        ("Restart Services", "Restart all OmaSign services", true),
    ];

    let command_items: Vec<ListItem> = commands
        .iter()
        .enumerate()
        .map(|(i, (name, desc, enabled))| {
            let is_selected = i == app.selected_command;
            let style = if is_selected {
                Style::default()
                    .bg(theme.selected_bg())
                    .fg(theme.selected_fg())
                    .add_modifier(Modifier::BOLD)
            } else if *enabled {
                Style::default().fg(theme.main_fg())
            } else {
                Style::default().fg(theme.inactive_fg())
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
                    Style::default().fg(theme.inactive_fg()),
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
            .border_style(Style::default().fg(theme.border())),
    );

    f.render_widget(commands_list, area);
}

fn render_transcript_tab(f: &mut Frame, app: &App, area: Rect) {
    let theme = &app.config.theme;
    
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .constraints([Constraint::Length(3), Constraint::Length(3), Constraint::Min(0)])
        .split(area);

    // Header with media title and entry count
    let header_text = vec![
        Line::from(vec![
            Span::styled("  Media: ", Style::default().fg(theme.inactive_fg())),
            Span::styled(
                app.current_media_title.as_deref().unwrap_or("None"),
                Style::default().fg(theme.title()),
            ),
            Span::raw("  |  "),
            Span::styled(
                format!("{} entries", app.transcript.len()),
                Style::default().fg(theme.hi_fg()),
            ),
            Span::raw("  |  / to search, Ctrl+C to clear"),
        ]),
    ];

    let header = Paragraph::new(header_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Transcript ")
                .border_style(Style::default().fg(theme.border())),
        );
    f.render_widget(header, chunks[0]);
    
    // Search bar
    let search_style = if app.search_mode {
        Style::default().fg(theme.hi_fg()).add_modifier(Modifier::BOLD)
    } else {
        Style::default().fg(theme.inactive_fg())
    };
    
    let search_text = if app.search_mode {
        vec![Line::from(vec![
            Span::styled("  Search: ", Style::default().fg(theme.title())),
            Span::styled(&app.transcript_search, search_style),
            Span::styled("█", Style::default().fg(theme.hi_fg())), // Cursor
            Span::styled("  (Enter to confirm, Esc to cancel)", Style::default().fg(theme.inactive_fg())),
        ])]
    } else if !app.transcript_search.is_empty() {
        vec![Line::from(vec![
            Span::styled("  Filter: ", Style::default().fg(theme.title())),
            Span::styled(&app.transcript_search, Style::default().fg(theme.hi_fg())),
            Span::styled(format!("  ({} matches)", app.get_filtered_transcript().len()), Style::default().fg(theme.inactive_fg())),
        ])]
    } else {
        vec![Line::from(Span::styled(
            "  Press / to search transcript",
            Style::default().fg(theme.inactive_fg()),
        ))]
    };
    
    let search_bar = Paragraph::new(search_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .border_style(Style::default().fg(if app.search_mode { theme.border_active() } else { theme.border() })),
        );
    f.render_widget(search_bar, chunks[1]);

    // Transcript content
    let filtered = app.get_filtered_transcript();
    let transcript_items: Vec<ListItem> = filtered
        .iter()
        .skip(app.transcript_scroll)
        .map(|entry| {
            // Truncate text to prevent overflow
            let display_text = if entry.text.len() > 80 {
                format!("{}...", &entry.text[..77])
            } else {
                entry.text.clone()
            };
            
            let line = Line::from(vec![
                Span::styled(
                    format!("[{}] ", entry.timestamp),
                    Style::default().fg(theme.inactive_fg()),
                ),
                Span::styled(display_text, Style::default().fg(theme.main_fg())),
            ]);
            ListItem::new(line)
        })
        .collect();

    let transcript_list = List::new(transcript_items).block(
        Block::default()
            .borders(Borders::ALL)
            .title(format!(" Entries ({}/{}) ", app.transcript_scroll + 1, filtered.len().max(1)))
            .border_style(Style::default().fg(theme.border())),
    );

    f.render_widget(transcript_list, chunks[2]);
}

fn render_settings_tab(f: &mut Frame, app: &App, area: Rect) {
    let theme = &app.config.theme;
    
    let settings = vec![
        (
            "Live Only Mode",
            if app.config.live_only { "ON - Skip ytdlp, use live transcription" } else { "OFF - Use ytdlp for YouTube when available" },
            app.config.live_only,
        ),
        (
            "Gemini STT (for slow CPUs)",
            if app.config.use_gemini { "ON - Use Gemini for transcription (cloud)" } else { "OFF - Use Whisper for transcription (local)" },
            app.config.use_gemini,
        ),
        (
            "Save & Apply Theme",
            "Save current theme and update waybar",
            true,
        ),
    ];

    let settings_items: Vec<ListItem> = settings
        .iter()
        .enumerate()
        .map(|(i, (name, desc, is_on))| {
            let is_selected = i == app.settings_selected;
            let style = if is_selected {
                Style::default()
                    .bg(theme.selected_bg())
                    .fg(theme.selected_fg())
                    .add_modifier(Modifier::BOLD)
            } else {
                Style::default().fg(theme.main_fg())
            };

            let indicator = if is_selected { "▶ " } else { "  " };
            let toggle = if i < 2 {
                if *is_on { "[●]" } else { "[○]" }
            } else {
                "[→]"
            };

            let line = Line::from(vec![
                Span::styled(indicator, style),
                Span::styled(toggle, Style::default().fg(if *is_on { Color::Green } else { theme.inactive_fg() })),
                Span::raw(" "),
                Span::styled(*name, style),
            ]);

            ListItem::new(vec![
                line,
                Line::from(Span::styled(
                    format!("      {}", desc),
                    Style::default().fg(theme.inactive_fg()),
                )),
                Line::from(""),
            ])
        })
        .collect();

    let settings_list = List::new(settings_items).block(
        Block::default()
            .borders(Borders::ALL)
            .title(" Settings (Enter to toggle) ")
            .title_alignment(Alignment::Left)
            .border_style(Style::default().fg(theme.border())),
    );

    f.render_widget(settings_list, area);
}

fn render_help_tab(f: &mut Frame, app: &App, area: Rect) {
    let theme = &app.config.theme;
    
    let help_text = vec![
        Line::from(""),
        Line::from(Span::styled("  NAVIGATION", Style::default().fg(theme.title()).add_modifier(Modifier::BOLD))),
        Line::from(vec![
            Span::styled("  ←/→, Tab       ", Style::default().fg(theme.hi_fg())),
            Span::styled("Navigate tabs", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  1-6            ", Style::default().fg(theme.hi_fg())),
            Span::styled("Jump to specific tab", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  ↑/↓, j/k       ", Style::default().fg(theme.hi_fg())),
            Span::styled("Navigate items / scroll transcript", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  Enter, Space   ", Style::default().fg(theme.hi_fg())),
            Span::styled("Execute / Toggle selected item", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(""),
        Line::from(Span::styled("  QUICK ACTIONS", Style::default().fg(theme.title()).add_modifier(Modifier::BOLD))),
        Line::from(vec![
            Span::styled("  Ctrl+A         ", Style::default().fg(theme.hi_fg())),
            Span::styled("Start audio capture", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  Ctrl+S         ", Style::default().fg(theme.hi_fg())),
            Span::styled("Stop audio capture", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  Ctrl+C         ", Style::default().fg(theme.hi_fg())),
            Span::styled("Clear transcript (in transcript tab)", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  q, Esc         ", Style::default().fg(theme.hi_fg())),
            Span::styled("Quit application", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(""),
        Line::from(Span::styled("  SYSTEM KEYBINDS", Style::default().fg(theme.title()).add_modifier(Modifier::BOLD))),
        Line::from(vec![
            Span::styled("  Super+;        ", Style::default().fg(theme.hi_fg())),
            Span::styled("Toggle Signer UI", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  Super+Alt+A    ", Style::default().fg(theme.hi_fg())),
            Span::styled("Translate System Audio", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(vec![
            Span::styled("  Super+Alt+T    ", Style::default().fg(theme.hi_fg())),
            Span::styled("Translate Selected Text", Style::default().fg(theme.main_fg())),
        ]),
        Line::from(""),
        Line::from(Span::styled("  CONFIG FILE", Style::default().fg(theme.title()).add_modifier(Modifier::BOLD))),
        Line::from(vec![
            Span::styled("  ", Style::default().fg(theme.inactive_fg())),
            Span::styled(OmaSignConfig::config_path().to_string_lossy().to_string(), Style::default().fg(theme.main_fg())),
        ]),
        Line::from(""),
        Line::from(Span::styled("  ABOUT", Style::default().fg(theme.title()).add_modifier(Modifier::BOLD))),
        Line::from(vec![
            Span::styled("  OmaSign Control Hub v1.1.0 - ", Style::default().fg(theme.main_fg())),
            Span::styled("Multi-Modal Accessibility Hub", Style::default().fg(theme.hi_fg())),
        ]),
        Line::from(Span::styled("  Real-time sign language translation system", Style::default().fg(theme.inactive_fg()))),
        Line::from(""),
    ];

    let help_block = Paragraph::new(help_text)
        .block(
            Block::default()
                .borders(Borders::ALL)
                .title(" Help & Keybindings ")
                .border_style(Style::default().fg(theme.border())),
        )
        .wrap(Wrap { trim: true });

    f.render_widget(help_block, area);
}
