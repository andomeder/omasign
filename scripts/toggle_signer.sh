#!/bin/bash
# Toggle OmaSign Signer window

WINDOW_ADDR=$(hyprctl clients -j | jq -r '.[] | select(.initialClass | startswith("chrome-localhost__renderer")) | .address')

if [ -z "$WINDOW_ADDR" ]; then
    notify-send "OmaSign" "Signer window not found. Is it running?"
    exit 1
fi

WORKSPACE=$(hyprctl clients -j | jq -r ".[] | select(.address == \"$WINDOW_ADDR\") | .workspace.name")

if [ "$WORKSPACE" = "special:omasign" ]; then
    # Get current monitor resolution
    read MON_WIDTH MON_HEIGHT <<< $(hyprctl monitors -j | jq -r '.[] | select(.focused == true) | "\(.width) \(.height)"')
    
    # Target Window Size (must match omasign.conf)
    WIN_WIDTH=320
    WIN_HEIGHT=380
    PADDING=20
    
    # Calculate Top-Left coordinates for Bottom-Right alignment
    TARGET_X=$((MON_WIDTH - WIN_WIDTH - PADDING))
    TARGET_Y=$((MON_HEIGHT - WIN_HEIGHT - PADDING))

    hyprctl dispatch movetoworkspace "current,address:$WINDOW_ADDR"
    hyprctl dispatch focuswindow "address:$WINDOW_ADDR"
    
    # Enforce position dynamically
    hyprctl dispatch moveactive exact $TARGET_X $TARGET_Y
    
    notify-send -t 1500 "OmaSign" "Signer Shown"
else
    hyprctl dispatch movetoworkspacesilent "special:omasign,address:$WINDOW_ADDR"
    notify-send -t 1500 "OmaSign" "Signer Hidden"
fi
