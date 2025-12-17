#!/bin/bash
# Toggle OmaSign Control Hub visibility
# Shows/hides the control hub from a special workspace
# Auto-hides after losing focus for a few seconds

WINDOW_TITLE="OmaSign Control"
SPECIAL_WS="special:omasign-control"
AUTO_HIDE_DELAY=3  # Seconds to wait before auto-hiding

# Find the control hub window by title
WINDOW_ADDR=$(hyprctl clients -j | jq -r ".[] | select(.title == \"$WINDOW_TITLE\") | .address")

if [ -z "$WINDOW_ADDR" ]; then
    notify-send "OmaSign" "Control Hub not found. Is it running?"
    exit 1
fi

# Kill any existing auto-hide watcher
pkill -f "omasign-control-autohide" 2>/dev/null || true

# Check current workspace
CURRENT_WS=$(hyprctl clients -j | jq -r ".[] | select(.address == \"$WINDOW_ADDR\") | .workspace.name")

if [ "$CURRENT_WS" = "$SPECIAL_WS" ]; then
    # Currently hidden -> Show it
    # Get current monitor dimensions for centering
    read MON_WIDTH MON_HEIGHT <<< $(hyprctl monitors -j | jq -r '.[] | select(.focused == true) | "\(.width) \(.height)"')
    
    # Control Hub size
    WIN_WIDTH=800
    WIN_HEIGHT=600
    
    # Calculate center position
    TARGET_X=$(( (MON_WIDTH - WIN_WIDTH) / 2 ))
    TARGET_Y=$(( (MON_HEIGHT - WIN_HEIGHT) / 2 ))
    
    # Get current workspace ID
    ACTIVE_WS=$(hyprctl activeworkspace -j | jq -r '.id')
    
    # Move to current workspace
    hyprctl dispatch movetoworkspacesilent "$ACTIVE_WS,address:$WINDOW_ADDR"
    
    # Make it floating and centered
    hyprctl dispatch setfloating "address:$WINDOW_ADDR"
    hyprctl dispatch resizewindowpixel "exact $WIN_WIDTH $WIN_HEIGHT,address:$WINDOW_ADDR"
    hyprctl dispatch movewindowpixel "exact $TARGET_X $TARGET_Y,address:$WINDOW_ADDR"
    
    # Focus it
    hyprctl dispatch focuswindow "address:$WINDOW_ADDR"
    
    # Start auto-hide watcher in background
    (
        exec -a "omasign-control-autohide" bash -c "
            sleep 1  # Initial grace period
            UNFOCUSED_COUNT=0
            while true; do
                sleep 1
                # Check if window still exists and is not in special workspace
                WS=\$(hyprctl clients -j | jq -r '.[] | select(.title == \"$WINDOW_TITLE\") | .workspace.name')
                if [ -z \"\$WS\" ] || [ \"\$WS\" = \"$SPECIAL_WS\" ]; then
                    exit 0  # Window gone or already hidden
                fi
                
                # Check if focused
                FOCUSED=\$(hyprctl activewindow -j | jq -r '.title')
                if [ \"\$FOCUSED\" != \"$WINDOW_TITLE\" ]; then
                    UNFOCUSED_COUNT=\$((UNFOCUSED_COUNT + 1))
                    if [ \$UNFOCUSED_COUNT -ge $AUTO_HIDE_DELAY ]; then
                        # Hide it
                        hyprctl dispatch movetoworkspacesilent \"$SPECIAL_WS,address:$WINDOW_ADDR\"
                        exit 0
                    fi
                else
                    UNFOCUSED_COUNT=0
                fi
            done
        "
    ) &
    
    notify-send -t 1500 "OmaSign" "Control Hub"
else
    # Currently visible -> Hide it
    hyprctl dispatch movetoworkspacesilent "$SPECIAL_WS,address:$WINDOW_ADDR"
    notify-send -t 1500 "OmaSign" "Control Hub Hidden"
fi
