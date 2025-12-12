#!/bin/bash
# Toggle OmaSign Signer window

WINDOW_ADDR=$(hyprctl clients -j | jq -r '.[] | select(.initialClass | startswith("chrome-localhost__renderer")) | .address')

if [ -z "$WINDOW_ADDR" ]; then
    notify-send "OmaSign" "Signer window not found. Is it running?"
    exit 1
fi

WORKSPACE=$(hyprctl clients -j | jq -r ".[] | select(.address == \"$WINDOW_ADDR\") | .workspace.name")

if [ "$WORKSPACE" = "special:omasign" ]; then
    hyprctl dispatch movetoworkspace "current,address:$WINDOW_ADDR"
    hyprctl dispatch focuswindow "address:$WINDOW_ADDR"
    notify-send -t 1500 "OmaSign" "Signer Shown"
else
    hyprctl dispatch movetoworkspacesilent "special:omasign,address:$WINDOW_ADDR"
    notify-send -t 1500 "OmaSign" "Signer Hidden"
fi
