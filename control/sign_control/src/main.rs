use crossterm::{
    event::{self, DisableMouseCapture, EnableMouseCapture, Event, KeyCode},
    execute,
    terminal::{disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen},
};
use futures_util::StreamExt;
use ratatui::{
    backend::CrosstermBackend,
    layout::{Constraint, Direction, Layout},
    style::{Color, Style, Stylize},
    widgets::{Block, Borders, List, ListItem},
    Frame, Terminal,
};
use std::io;
use tokio::sync::mpsc;
use tokio_tungstenite::connect_async;

struct App {
    logs: Vec<String>,
}

impl App {
    fn new() -> App {
        App { logs: Vec::new() }
    }
    fn add_log(&mut self, log: String) {
        self.logs.push(log);
        if self.logs.len() > 100 {
            self.logs.remove(0);
        }
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    // --- Setup Terminal---
    enable_raw_mode()?;
    let mut stdout = io::stdout();
    execute!(stdout, EnterAlternateScreen, EnableMouseCapture)?;
    let backend = CrosstermBackend::new(stdout);
    let mut terminal = Terminal::new(backend)?;

    let mut app = App::new();
    app.add_log("INFO: OmaSign Control Hub Initializing...".into());
    app.add_log("INFO: Connecting to Daemon on ws://localhost:8765...".into());

    // --- Connect to WebSocket ---
    let (ws_sender, ws_receiver) = match connect_async("ws://localhost:8765").await {
        Ok((stream, _)) => {
            app.add_log("✓ SUCCESS: Connected to OmaSign Daemon!".into());
            stream.split()
        }
        Err(e) => {
            app.add_log(format!("✗ ERROR: Could not to OmaSign Daemon: {}", e));
            // Run the UI loop once to show the error
            terminal.draw(|f| ui(f, &app))?;
            tokio::time::sleep(tokio::time::Duration::from_secs(5)).await;
            // Restore the terminal
            disable_raw_mode()?;
            execute!(terminal.backend_mut(), LeaveAlternateScreen, DisableMouseCapture)?;
            terminal.show_cursor()?;
            return Ok(());
        }
    };

    //Create a channel to bridge the sync and async worlds
    let (tx, mut rx) = mpsc::channel::<String>(100);

    //Spawn a talk to listen for websocket messages
    tokio::spawn(async move {
        let mut read = ws_receiver;
        while let Some(Ok(msg)) = read.next().await {
            if let tokio_tungstenite::tungstenite::Message::Text(text) = msg {
                if tx.send(text.to_string()).await.is_err() {
                    break; // Channel closed, exit the loop
                }
            }
        }
    });

    // Main event loop
    loop {
        // Draw the ui
        terminal.draw(|f| ui(f, &app))?;

        //Check for new logs from the WebSocket task
        if let Ok(log_msg) = rx.try_recv() {
            app.add_log(log_msg);
        }

        // Handle keyboard input (non-blocking)
        if event::poll(std::time::Duration::from_millis(50))? {
            if let Event::Key(key) = event::read()? {
                if key.code == KeyCode::Char('q') {
                    app.add_log("INFO: 'q' pressed. Shutting down...".into());
                    break;
                }
            }
        }
    }

    // --- Restore the terminal ---
    disable_raw_mode()?;
    execute!(terminal.backend_mut(), LeaveAlternateScreen, DisableMouseCapture)?;
    terminal.show_cursor()?;
    Ok(())
}

fn ui(f: &mut Frame, app: &App) {
    let chunks = Layout::default()
        .direction(Direction::Vertical)
        .margin(1)
        .constraints([Constraint::Min(0)].as_ref())
        .split(f.area());

    let log_items: Vec<ListItem> = app.logs.iter().rev().map(|m| {
        let style = if m.starts_with("✗") || m.starts_with("ERROR") {
            Style::default().fg(Color::Red)
        } else if m.starts_with("✓") || m.starts_with("SUCCESS") {
            Style::default().fg(Color::Green)
        } else if m.starts_with("🧠") || m.starts_with("🚀") {
            Style::default().fg(Color::Cyan)
        } else{
            Style::default().fg(Color::White)
        };
        ListItem::new(m.clone()).style(style)
    }).collect();

    let logs_list = List::new(log_items)
        .block(Block::default().borders(Borders::ALL).title("OmaSign Control Hub (Press 'q' to quit) ").bold())
        .style(Style::default());


    f.render_widget(logs_list, chunks[0]);
}
