#!/bin/bash
# Toggles the real-time capture of system audio for OmaSign

DAEMON_WS="ws://localhost:8765"
PID_FILE="/tmp/omasign_audio_capture.pid"

# Check if the process is actually running (not just if PID file exists)
if [ -f "$PID_FILE" ]; then
    PID=$(cat "$PID_FILE")
    
    # Check if the process with this PID is still running
    if kill -0 "$PID" 2>/dev/null; then
        # Process is running, so stop it
        echo "Stopping audio capture (PID: $PID)..."
        kill "$PID"
        rm "$PID_FILE"
        
        # Send a final message to cleanly close the stream on the server
        echo '{"type":"STOP_STREAM"}' | websocat -n1 "$DAEMON_WS" 2>/dev/null || true
        
        notify-send "OmaSign" "Audio translation stopped."
    else
        # PID file exists but process is not running - clean up stale PID file
        echo "Cleaning up stale PID file..."
        rm "$PID_FILE"
        
        # Continue to start the capture
        echo "Starting audio capture..."
        notify-send "OmaSign" "Starting audio translation..."
        
        ffmpeg -f pulse -i @DEFAULT_MONITOR@ -ac 1 -ar 16000 -f s16le - \
            2>/dev/null | websocat --binary - "$DAEMON_WS" &
        
        echo $! > "$PID_FILE"
        echo "Audio capture started (PID: $!)"
    fi
else
    # No PID file exists, start the capture
    echo "Starting audio capture..."
    notify-send "OmaSign" "Starting audio translation..."
    
    ffmpeg -f pulse -i @DEFAULT_MONITOR@ -ac 1 -ar 16000 -f s16le - \
        2>/dev/null | websocat --binary - "$DAEMON_WS" &
    
    echo $! > "$PID_FILE"
    echo "Audio capture started (PID: $!)"
fi
