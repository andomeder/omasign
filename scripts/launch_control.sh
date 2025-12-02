#!/bin/bash
# Launcher for OmaSign Control Hub
# Ensures daemon is running before launching control hub

set -e

# Get project directory
PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
CONTROL_BIN="$PROJECT_DIR/control/sign_control/target/release/sign_control"
DAEMON_SCRIPT="$PROJECT_DIR/daemon/app.py"

# Check if control hub binary exists
if [ ! -f "$CONTROL_BIN" ]; then
    notify-send "OmaSign Error" "Control hub not built. Run: make build-rust" || true
    exit 1
fi

# Function to check if daemon is running
check_daemon() {
    pgrep -f "python.*daemon/app.py" > /dev/null
}

# Check if daemon is running
if ! check_daemon; then
    notify-send "OmaSign" "Starting daemon..." || true
    
    # Find Python virtual environment
    if [ -f "$PROJECT_DIR/.venv/bin/python" ]; then
        PYTHON_BIN="$PROJECT_DIR/.venv/bin/python"
    else
        PYTHON_BIN="python3"
    fi
    
    # Start daemon in background
    if command -v kitty &> /dev/null; then
        nohup kitty --title "OmaSign Daemon" -e "$PYTHON_BIN" "$DAEMON_SCRIPT" > /dev/null 2>&1 &
    else
        nohup "$PYTHON_BIN" "$DAEMON_SCRIPT" > "$PROJECT_DIR/daemon.log" 2>&1 &
    fi
    
    # Wait for daemon to be ready (max 10 seconds)
    for i in {1..20}; do
        sleep 0.5
        if check_daemon; then
            break
        fi
    done
fi

# Launch control hub
exec "$CONTROL_BIN"
