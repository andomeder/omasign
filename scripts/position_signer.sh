#!/bin/bash
# Position and size the OmaSign Signer window based on current monitor
# Called on startup and by toggle script

WINDOW_ADDR=$(hyprctl clients -j | jq -r '.[] | select(.initialClass | startswith("chrome-localhost__renderer")) | .address')

if [ -z "$WINDOW_ADDR" ]; then
    exit 1
fi

# Get current monitor resolution
read MON_WIDTH MON_HEIGHT <<< $(hyprctl monitors -j | jq -r '.[] | select(.focused == true) | "\(.width) \(.height)"')

# Calculate window size based on monitor
# Laptop (<=1366): 320x380
# Larger monitors: scale up proportionally
if [ "$MON_WIDTH" -le 1400 ]; then
    # Laptop / small screen
    WIN_WIDTH=320
    WIN_HEIGHT=380
else
    # Larger monitor - scale up
    # Base ratio: 320/1366 ≈ 0.234 of screen width
    # But cap it so it doesn't get too big
    WIN_WIDTH=$(( MON_WIDTH * 24 / 100 ))  # ~24% of screen width
    WIN_HEIGHT=$(( WIN_WIDTH * 380 / 320 ))  # Maintain aspect ratio
    
    # Cap maximum size
    [ "$WIN_WIDTH" -gt 480 ] && WIN_WIDTH=480
    [ "$WIN_HEIGHT" -gt 570 ] && WIN_HEIGHT=570
fi

PADDING=20

# Calculate position for bottom-right alignment
TARGET_X=$((MON_WIDTH - WIN_WIDTH - PADDING))
TARGET_Y=$((MON_HEIGHT - WIN_HEIGHT - PADDING))

# Apply size and position
hyprctl dispatch resizewindowpixel "exact $WIN_WIDTH $WIN_HEIGHT,address:$WINDOW_ADDR"
hyprctl dispatch movewindowpixel "exact $TARGET_X $TARGET_Y,address:$WINDOW_ADDR"
