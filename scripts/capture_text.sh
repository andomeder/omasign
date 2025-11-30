#!/bin/bash
# Captures selected text and sends it to the daemon.

# Get clipboard content (for Wayland)
SELECTED_TEXT=$(wl-paste -p --no-newline) # -p for primary selection (highlited text)

# Check if there is any text
if [ -n "$SELECTED_TEXT" ]; then
  # Send the text to the daemon via websocat
  echo "$SELECTED_TEXT" | websocat -n1 --close-status-code 1000 ws://localhost:8765 2>/dev/null
else
  # Send a notification if nothing was selected
  notify-send "OmaSign" "No text selected in clipboard."
fi
