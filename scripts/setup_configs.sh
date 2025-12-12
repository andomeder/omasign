#!/bin/bash

# This script idempotently injects OmaSign configurations into Omarchy files.

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

PROJECT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )/.." >/dev/null 2>&1 && pwd )"

# --- Helper function to append a block of text if a header isn't found ---
inject_config() {
    local file="$1"
    local header="$2"
    local content="$3"

    # Create the file if it doesn't exist
    touch "$file"

    if ! grep -qF "$header" "$file"; then
        printf "\n%s\n" "$header" >> "$file"
        printf "%s\n" "$content" >> "$file"
        printf "  $(printf "$GREEN")✓ Injected config into: %s$(printf "$NC")\n" "$file"
    else
        printf "  $(printf "$GREEN")✓ Config already exists in: %s$(printf "$NC")\n" "$file"
    fi
}

# --- Main Injection Logic ---
printf "$(printf "$YELLOW")--- Injecting OmaSign configurations... ---$(printf "$NC")\n"

# 1. Autostart Configuration
AUTOSTART_FILE="$HOME/.config/hypr/autostart.conf"
AUTOSTART_HEADER="# --- OmaSign Autostart ---"
AUTOSTART_CONTENT="exec-once = make -C $PROJECT_DIR run"
inject_config "$AUTOSTART_FILE" "$AUTOSTART_HEADER" "$AUTOSTART_CONTENT"

# 2. Bindings Configuration
BINDINGS_FILE="$HOME/.config/hypr/bindings.conf"
BINDINGS_HEADER="# --- OmaSign Keybinds ---"
read -r -d '' BINDINGS_CONTENT << EOM
bindd = SUPER, SEMICOLON, Toggle Signer UI, exec, $PROJECT_DIR/scripts/toggle_signer.sh
bindd = SUPER ALT, A, Translate System Audio, exec, $PROJECT_DIR/scripts/capture_audio.sh
bindd = SUPER ALT, T, Translate Selected Text, exec, $PROJECT_DIR/scripts/capture_text.sh
bindd = SUPER ALT, V, Activate Visual Command, exec, $PROJECT_DIR/scripts/sign_to_command.sh
EOM
inject_config "$BINDINGS_FILE" "$BINDINGS_HEADER" "$BINDINGS_CONTENT"

# 3. Hyprlock Configuration
HYPRLOCK_FILE="$HOME/.config/hypr/hyprlock.conf"
HYPRLOCK_HEADER="# --- OmaSign Sign-In Widget ---"
read -r -d '' HYPRLOCK_CONTENT << EOM
widget {
    type = button
    text = 󰌋 Sign In
    on_click = $PROJECT_DIR/scripts/unlock_with_sign.sh
    # Add other styling here if needed
}
EOM
inject_config "$HYPRLOCK_FILE" "$HYPRLOCK_HEADER" "$HYPRLOCK_CONTENT"

# 4. NEW: Window Rule Configuration
WINDOWS_FILE="$HOME/.config/hypr/windows.conf"
WINDOWS_HEADER="# --- OmaSign Window Rules ---"
read -r -d '' WINDOWS_CONTENT << EOM
# --- OmaSign Window Rules ---
windowrulev2 = float,initialClass:^(chrome-localhost__renderer)(.*)$
windowrulev2 = size 320 380,initialClass:^(chrome-localhost__renderer)(.*)$
windowrulev2 = move 75% 48%,initialClass:^(chrome-localhost__renderer)(.*)$
windowrulev2 = pin,initialClass:^(chrome-localhost__renderer)(.*)$
windowrulev2 = workspace special:omasign silent,initialClass:^(chrome-localhost__renderer)(.*)$
EOM
inject_config "$WINDOWS_FILE" "$WINDOWS_HEADER" "$WINDOWS_CONTENT"

# 5. Create placeholder scripts
printf "$(printf "$YELLOW")--- Creating placeholder scripts... ---$(printf "$NC")\n"
mkdir -p "$PROJECT_DIR/scripts"
touch "$PROJECT_DIR/scripts/toggle_signer.sh"
touch "$PROJECT_DIR/scripts/capture_audio.sh"
touch "$PROJECT_DIR/scripts/sign_to_command.sh"
touch "$PROJECT_DIR/scripts/unlock_with_sign.sh"
chmod +x $PROJECT_DIR/scripts/*.sh
printf "  $(printf "$GREEN")✓ Scripts are present and executable.$(printf "$NC")\n"
