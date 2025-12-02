#!/bin/bash
# Install OmaSign Control Hub desktop entry

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"
DESKTOP_FILE="$HOME/.local/share/applications/omasign-control.desktop"
LAUNCHER_SCRIPT="$PROJECT_DIR/scripts/launch_control.sh"

printf "${YELLOW}Installing OmaSign Control Hub desktop entry...${NC}\n"

# Create applications directory if it doesn't exist
mkdir -p "$HOME/.local/share/applications"

# Create the launcher script first
printf "${YELLOW}Creating launcher script...${NC}\n"
cat > "$LAUNCHER_SCRIPT" << 'LAUNCHER_EOF'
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
LAUNCHER_EOF

chmod +x "$LAUNCHER_SCRIPT"
printf "${GREEN}✓ Launcher script created at: $LAUNCHER_SCRIPT${NC}\n"

# Create desktop entry with resolved paths
cat > "$DESKTOP_FILE" << EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=OmaSign Control Hub
Comment=Real-time sign language translation control panel
Icon=preferences-desktop-accessibility
Exec=${LAUNCHER_SCRIPT}
Path=${PROJECT_DIR}
Terminal=false
Categories=Utility;Accessibility;AudioVideo;
Keywords=sign;language;translation;accessibility;deaf;asl;
StartupNotify=true
StartupWMClass=sign_control
EOF

chmod +x "$DESKTOP_FILE"

# Update desktop database
if command -v update-desktop-database &> /dev/null; then
    update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
    printf "${GREEN}✓ Desktop database updated${NC}\n"
fi

printf "${GREEN}✓ Desktop entry installed at: $DESKTOP_FILE${NC}\n"
printf "${YELLOW}You can now launch OmaSign Control Hub from your application menu!${NC}\n"
printf "${YELLOW}Try: gtk-launch omasign-control or use uwsm(iffy)${NC}\n"
