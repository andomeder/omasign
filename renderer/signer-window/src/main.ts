import "./style.css";

// This file can be minimal since Tauri loads the Angular app directly
// The Rust backend handles WebSocket communication

console.log("🚀 OmaSign Tauri Window Initialized");

// Optional: Add any Tauri-specific initialization here
if (window.__TAURI__) {
  console.log("✓ Running in Tauri environment");
}
