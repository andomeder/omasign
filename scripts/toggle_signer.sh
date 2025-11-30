#!/bin/bash
#
# Toggles the OmaSign Signer window using Hyprland's special workspace feature.
# This acts like a scratchpad, providing a true show/hide toggle.

WINDOW_TITLE="OmaSign Signer"

# Check if the window exists on the special workspace
IS_HIDDEN=$(hyprctl clients -j | jq -r ".[] | select(.title == \"$WINDOW_TITLE\" and .workspace.name == \"special:omasign\") | .address")

if [ -n "$IS_HIDDEN" ]; then
    # If it's hidden, bring it to the current workspace and apply rules.
    hyprctl --batch "\
        dispatch movetoworkspace current,title:\"$WINDOW_TITLE\"; \
        dispatch alterzorder top,title:\"$WINDOW_TITLE\""
    notify-send -t 1500 "OmaSign" "Signer Shown"
else
    # If it's not hidden (or doesn't exist), move it to the special workspace.
    # 'movetoworkspacesilent' will create the window on the special workspace if it doesn't exist.
    hyprctl dispatch movetoworkspacesilent special:omasign,title:"$WINDOW_TITLE"
    notify-send -t 1500 "OmaSign" "Signer Hidden"
fi
