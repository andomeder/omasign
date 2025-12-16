#!/bin/bash
# Toggle OmaSign Signer window visibility
# Uses pin/unpin since pinned windows can't be moved to other workspaces

SCRIPT_DIR="$(dirname "$(readlink -f "$0")")"

WINDOW_ADDR=$(hyprctl clients -j | jq -r '.[] | select(.initialClass | startswith("chrome-localhost__renderer")) | .address')

if [ -z "$WINDOW_ADDR" ]; then
    notify-send "OmaSign" "Signer window not found. Is it running?"
    exit 1
fi

# Check if window is currently pinned (visible) or unpinned (hidden)
IS_PINNED=$(hyprctl clients -j | jq -r ".[] | select(.address == \"$WINDOW_ADDR\") | .pinned")

if [ "$IS_PINNED" = "true" ]; then
    # Currently visible (pinned) -> Hide it
    # Unpin first (so it can be moved), then move to special workspace
    hyprctl dispatch pin "address:$WINDOW_ADDR"
    hyprctl dispatch movetoworkspacesilent "special:omasign,address:$WINDOW_ADDR"
    notify-send -t 1500 "OmaSign" "Signer Hidden"
else
    # Currently hidden -> Show it
    # Get current workspace ID
    CURRENT_WS=$(hyprctl activeworkspace -j | jq -r '.id')

    # Move window from special workspace to current workspace
    hyprctl dispatch movetoworkspacesilent "$CURRENT_WS,address:$WINDOW_ADDR"
    
    # Pin it so it stays visible across workspaces
    hyprctl dispatch pin "address:$WINDOW_ADDR"
    
    # Position and size based on current monitor
    "$SCRIPT_DIR/position_signer.sh"
    
    notify-send -t 1500 "OmaSign" "Signer Shown"
fi
