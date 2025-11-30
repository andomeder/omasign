// Prevents additional console window on Windows in release
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::{Deserialize, Serialize};
use std::sync::{Arc, Mutex};
use tauri::{Manager, State, WebviewWindow};
use tokio_tungstenite::{connect_async, tungstenite::protocol::Message};
use futures_util::StreamExt;

#[derive(Clone, Serialize, Deserialize, Debug)]
struct DaemonMessage {
    #[serde(rename = "type")]
    msg_type: String,
    #[serde(flatten)]
    data: serde_json::Value,
}

#[derive(Clone, Serialize)]
struct TranslatePayload {
    text: String,
}

// Shared state to hold current text
struct AppState {
    current_text: Arc<Mutex<String>>,
}

// Tauri command that Angular can call to get the current text
#[tauri::command]
fn get_current_text(state: State<AppState>) -> String {
    let text = state.current_text.lock().unwrap();
    text.clone()
}

// Connect to daemon and update shared state
async fn connect_to_daemon(state: Arc<Mutex<String>>, window: WebviewWindow) {
    println!("🔌 Connecting to OmaSign daemon at ws://localhost:8765...");
    
    // Give Angular time to initialize
    tokio::time::sleep(tokio::time::Duration::from_secs(2)).await;
    
    // Set initial text
    {
        let mut text = state.lock().unwrap();
        *text = "Waiting for command...".to_string();
    }
    
    // Call JavaScript directly instead of using events
    let _ = window.eval(&format!(
        "window.postMessage({{ type: 'HCI_TRANSLATE', text: 'OmaSign connected' }}, 'http://localhost:4200');"
    ));
    
    match connect_async("ws://localhost:8765").await {
        Ok((ws_stream, _)) => {
            println!("✓ Connected to daemon!");
            let (_, mut read) = ws_stream.split();
            
            while let Some(msg) = read.next().await {
                match msg {
                    Ok(Message::Text(text)) => {
                        match serde_json::from_str::<DaemonMessage>(&text) {
                            Ok(daemon_msg) => {
                                println!("📥 Received from daemon: {:?}", daemon_msg);
                                
                                match daemon_msg.msg_type.as_str() {
                                    "PLAYBACK_QUEUE" => {
                                        if let Some(queue) = daemon_msg.data.get("queue") {
                                            if let Some(chunks) = queue.as_array() {
                                                for chunk in chunks {
                                                    if let Some(chunk_text) = chunk.get("text").and_then(|t| t.as_str()) {
                                                        println!("📤 Sending to Angular: {}", chunk_text);
                                                        
                                                        // Update shared state
                                                        {
                                                            let mut current = state.lock().unwrap();
                                                            *current = chunk_text.to_string();
                                                        }
                                                        
                                                        // Send via postMessage (no ACL needed)
                                                        let escaped = chunk_text.replace('\\', "\\\\").replace('\'', "\\'");
                                                        let js = format!(
                                                            "window.postMessage({{ type: 'HCI_TRANSLATE', text: '{}' }}, 'http://localhost:4200');",
                                                            escaped
                                                        );
                                                        let _ = window.eval(&js);
                                                        
                                                        tokio::time::sleep(tokio::time::Duration::from_secs(4)).await;
                                                    }
                                                }
                                            }
                                        }
                                    }
                                    "INFO" | "STATUS" => {
                                        if let Some(message) = daemon_msg.data.get("message").and_then(|m| m.as_str()) {
                                            println!("📤 Sending info to Angular: {}", message);
                                            
                                            {
                                                let mut current = state.lock().unwrap();
                                                *current = message.to_string();
                                            }
                                            
                                            let escaped = message.replace('\\', "\\\\").replace('\'', "\\'");
                                            let js = format!(
                                                "window.postMessage({{ type: 'HCI_TRANSLATE', text: '{}' }}, 'http://localhost:4200');",
                                                escaped
                                            );
                                            let _ = window.eval(&js);
                                        }
                                    }
                                    _ => {
                                        println!("ℹ️ Ignoring message type: {}", daemon_msg.msg_type);
                                    }
                                }
                            }
                            Err(e) => {
                                eprintln!("⚠ Failed to parse daemon message: {}", e);
                            }
                        }
                    }
                    Ok(_) => {}
                    Err(e) => {
                        eprintln!("⚠ WebSocket error: {}", e);
                        break;
                    }
                }
            }
            
            println!("🔌 Disconnected from daemon");
        }
        Err(e) => {
            eprintln!("✗ Failed to connect to daemon: {}", e);
        }
    }
}

fn main() {
    let current_text = Arc::new(Mutex::new(String::from("Initializing...")));
    
    tauri::Builder::default()
        .manage(AppState {
            current_text: current_text.clone(),
        })
        .invoke_handler(tauri::generate_handler![get_current_text])
        .setup(move |app| {
            println!("🚀 Tauri app setup started");
            
            match app.get_webview_window("main") {
                Some(window) => {
                    println!("✓ Got webview window");
                    
                    let state_clone = current_text.clone();
                    let window_clone = window.clone();
                    tauri::async_runtime::spawn(async move {
                        connect_to_daemon(state_clone, window_clone).await;
                    });
                }
                None => {
                    eprintln!("✗ Failed to get main window!");
                }
            }
            
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
