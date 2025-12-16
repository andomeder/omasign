import asyncio
import json
from pathlib import Path
from typing import Optional

import numpy as np
import websockets
from stt import whisper_handler, gemini_stt_handler
from stt.audio_source_detector import AudioDownloader, AudioSourceDetector
from translation import gemini_handler
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

# -- Global State --
CLIENTS = set()
WHISPER_MODEL = None
MODEL_LOADING_LOCK = asyncio.Lock()
AUDIO_DETECTOR = AudioSourceDetector()
AUDIO_DOWNLOADER = AudioDownloader()

# Buffer for accumulating audio chunks
AUDIO_BUFFER = bytearray()
BUFFER_DURATION_SEC = 3  # Transcribe every 3 seconds of audio
SAMPLE_RATE = 16000
BUFFER_SIZE = SAMPLE_RATE * BUFFER_DURATION_SEC * 2  # 2 bytes per sample (int16)

AUDIO_CAPTURE_PROCESS = None

# Playback synchronization state
current_playback_start_time = None
is_paused = False
paused_at_time = 0
current_session_chunks = []  # Accumulate chunks for current session
last_chunk_timestamp = 0  # Track the last timestamp we assigned
current_player_name: Optional[str] = None  # Track active MPRIS player

# Configuration state (synced with control hub)
CONFIG = {
    "live_only": True,  # Default to live-only mode
    "use_gemini": True,  # Default to hybrid (Whisper + Gemini)
}

# Transcript accumulator for Gemini consolidation
TRANSCRIPT_BUFFER = []
TRANSCRIPT_BUFFER_LOCK = asyncio.Lock()
CURRENT_MEDIA_TITLE: Optional[str] = None

# Patterns to filter out (silence, noise, etc.)
BLANK_PATTERNS = [
    "[BLANK_AUDIO]",
    "[SILENCE]",
    "[MUSIC]",
    "[APPLAUSE]",
    "(BLANK_AUDIO)",
    "(SILENCE)",
]


def is_blank_or_noise(text: str) -> bool:
    """Check if text is just blank audio markers or noise."""
    if not text or not text.strip():
        return True

    # Remove all blank patterns and see what's left
    cleaned = text.strip()
    for pattern in BLANK_PATTERNS:
        cleaned = cleaned.replace(pattern, "")

    # Remove punctuation and whitespace
    cleaned = cleaned.strip(" .,!?;:")

    # If nothing meaningful left, it's blank
    return len(cleaned) < 3


def clean_text(text: str) -> str:
    """Remove blank audio markers from text."""
    cleaned = text
    for pattern in BLANK_PATTERNS:
        cleaned = cleaned.replace(pattern, "")

    # Clean up extra whitespace and punctuation
    import re

    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"^\s*[.,;:]+\s*", "", cleaned)
    cleaned = re.sub(r"\s*[.,;:]+\s*$", "", cleaned)
    cleaned = cleaned.strip()

    return cleaned


# -- Config File Handling --
def load_config():
    """Load config from ~/.config/omasign/config.toml if it exists."""
    global CONFIG
    config_path = Path.home() / ".config" / "omasign" / "config.toml"

    if config_path.exists():
        try:
            import tomllib

            with open(config_path, "rb") as f:
                data = tomllib.load(f)
                CONFIG["live_only"] = data.get("live_only", True)
                CONFIG["use_gemini"] = data.get("use_gemini", True)
                print(
                    f"✓ Loaded config: live_only={CONFIG['live_only']}, use_gemini={CONFIG['use_gemini']}"
                )
        except Exception as e:
            print(f"⚠ Could not load config: {e}")

    # Apply config to audio downloader
    AUDIO_DOWNLOADER.set_live_only(CONFIG["live_only"])


# -- Websocket Handlers --
async def register(websocket):
    """Adds a new client to the set of connected clients."""
    CLIENTS.add(websocket)
    print(f"✓ Client connected. Total clients: {len(CLIENTS)}")


async def unregister(websocket):
    """Removes a client from the set."""
    CLIENTS.remove(websocket)
    print(f"🔌 Client disconnected. Total clients: {len(CLIENTS)}")


async def broadcast(message):
    """Sends a message to all connected clients."""
    if CLIENTS:
        message_json = json.dumps(message)
        print(f"📡 Broadcasting: {message_json}")
        tasks = [client.send(message_json) for client in CLIENTS]
        await asyncio.gather(*tasks, return_exceptions=True)


async def handler(websocket):
    """The main websocket handler, receives messages from clients."""
    await register(websocket)
    try:
        try:
            request_path = (
                websocket.request.path
                if hasattr(websocket, "request")
                else getattr(websocket, "path", "/")
            )
        except AttributeError:
            request_path = "/"

        if request_path == "/":
            await websocket.send(json.dumps({"type": "INFO", "message": "OmaSign Hub Connected."}))
            # Send current config state
            await websocket.send(
                json.dumps(
                    {
                        "type": "CONFIG_SYNC",
                        "live_only": CONFIG["live_only"],
                        "use_gemini": CONFIG["use_gemini"],
                    }
                )
            )

        # Listen for incoming messages
        async for message in websocket:
            try:
                # Check if it's binary data (audio chunks)
                if isinstance(message, bytes):
                    await handle_audio_chunk(message)
                    continue

                # Try to parse as JSON command
                try:
                    data = json.loads(message)
                    command_type = data.get("type")

                    if command_type in ("START_AUDIO_CAPTURE", "StartAudioCapture"):
                        await start_audio_capture()
                    elif command_type in ("STOP_AUDIO_CAPTURE", "StopAudioCapture"):
                        await stop_audio_capture()
                    elif command_type == "PLAYBACK_PAUSE":
                        await handle_playback_pause()
                    elif command_type == "PLAYBACK_RESUME":
                        await handle_playback_resume()
                    elif command_type == "PLAYBACK_SEEK":
                        await handle_playback_seek(data.get("time", 0))
                    elif command_type == "SetLiveOnly":
                        await handle_set_live_only(data.get("enabled", True))
                    elif command_type == "SetUseGemini":
                        await handle_set_use_gemini(data.get("enabled", True))
                    elif command_type == "CONFIG_UPDATE":
                        # Handle config update from control hub
                        if "live_only" in data:
                            await handle_set_live_only(data["live_only"])
                        if "use_gemini" in data:
                            await handle_set_use_gemini(data["use_gemini"])
                    elif command_type == "RequestTranscript":
                        await send_consolidated_transcript()
                    elif command_type == "ClearTranscript":
                        await clear_transcript()
                    elif command_type == "SUMMARIZE_CHUNKS":
                        await handle_summarize_chunks(data.get("chunks", []))
                    else:
                        print(f"ℹ︎ Received unknown JSON command type: {command_type}")

                except json.JSONDecodeError:
                    # If it's not JSON and not bytes, treat as text command
                    if isinstance(message, str) and message.strip():
                        await handle_text_command(message)

            except Exception as e:
                print(f"✗ Error processing a message: {e}")

    except (ConnectionClosedError, ConnectionClosedOK):
        print("ℹ︎ Client disconnected gracefully.")
    except websockets.exceptions.InvalidMessage:
        print("ℹ︎ Quick client disconnect (message already processed)")
    except Exception as e:
        print(f"✗ An unexpected error occurred in the handler: {e}")
        import traceback

        traceback.print_exc()
    finally:
        await unregister(websocket)


async def handle_set_live_only(enabled: bool):
    """Handle live-only mode toggle."""
    global CONFIG
    CONFIG["live_only"] = enabled
    AUDIO_DOWNLOADER.set_live_only(enabled)
    await broadcast(
        {
            "type": "CONFIG_SYNC",
            "live_only": enabled,
        }
    )
    await broadcast(
        {
            "type": "INFO",
            "message": f"📡 Live-only mode: {'ON' if enabled else 'OFF'}",
        }
    )


async def handle_set_use_gemini(enabled: bool):
    """Handle Gemini toggle."""
    global CONFIG
    CONFIG["use_gemini"] = enabled
    await broadcast(
        {
            "type": "CONFIG_SYNC",
            "use_gemini": enabled,
        }
    )
    await broadcast(
        {
            "type": "INFO",
            "message": f"🧠 Gemini AI: {'ON (Hybrid mode)' if enabled else 'OFF (Whisper only)'}",
        }
    )


async def send_consolidated_transcript():
    """Send the consolidated transcript to clients."""
    async with TRANSCRIPT_BUFFER_LOCK:
        if not TRANSCRIPT_BUFFER:
            await broadcast(
                {
                    "type": "TRANSCRIPT_UPDATE",
                    "transcript": "",
                    "title": CURRENT_MEDIA_TITLE,
                }
            )
            return

        # Consolidate using Gemini if available
        full_text = " ".join(TRANSCRIPT_BUFFER)

        if CONFIG["use_gemini"] and gemini_handler.model is not None:
            try:
                # Use Gemini to clean up and consolidate the transcript
                consolidated = await consolidate_transcript_with_gemini(full_text)
                await broadcast(
                    {
                        "type": "TRANSCRIPT_UPDATE",
                        "transcript": consolidated,
                        "title": CURRENT_MEDIA_TITLE,
                    }
                )
            except Exception as e:
                print(f"⚠ Gemini consolidation failed: {e}")
                await broadcast(
                    {
                        "type": "TRANSCRIPT_UPDATE",
                        "transcript": full_text,
                        "title": CURRENT_MEDIA_TITLE,
                    }
                )
        else:
            await broadcast(
                {
                    "type": "TRANSCRIPT_UPDATE",
                    "transcript": full_text,
                    "title": CURRENT_MEDIA_TITLE,
                }
            )


async def consolidate_transcript_with_gemini(text: str) -> str:
    """Use Gemini to clean up and consolidate transcript chunks."""
    if gemini_handler.model is None or gemini_handler.client is None:
        return text

    prompt = f"""Clean up and consolidate this transcript. 
Fix any obvious transcription errors, remove filler words, and make it readable.
Keep the meaning intact. If there's context about what this is (like a podcast name), 
use that to correct any misheard words.

Transcript:
{text}

Cleaned transcript:"""

    try:
        loop = asyncio.get_event_loop()
        client = gemini_handler.client  # Capture for closure

        def _sync_consolidate():
            response = client.models.generate_content(
                model="gemini-2.5-flash-lite",
                contents=prompt,
            )
            if response.text is None:
                return text
            return response.text.strip()

        return await loop.run_in_executor(None, _sync_consolidate)
    except Exception as e:
        print(f"⚠ Consolidation error: {e}")
        return text


async def clear_transcript():
    """Clear the transcript buffer."""
    global TRANSCRIPT_BUFFER, CURRENT_MEDIA_TITLE
    async with TRANSCRIPT_BUFFER_LOCK:
        TRANSCRIPT_BUFFER = []
        CURRENT_MEDIA_TITLE = None
    await broadcast(
        {
            "type": "INFO",
            "message": "📝 Transcript cleared",
        }
    )


async def handle_summarize_chunks(chunks: list):
    """Handle request from renderer to summarize compressed chunks."""
    if not chunks:
        return

    print(f"📝 Summarizing {len(chunks)} compressed chunks...")

    # Filter out blank/noise chunks before combining
    filtered_chunks = []
    for chunk in chunks:
        chunk_text = chunk.get("text", "")
        if chunk_text and not is_blank_or_noise(chunk_text):
            cleaned = clean_text(chunk_text)
            if cleaned:
                filtered_chunks.append({**chunk, "text": cleaned})

    if not filtered_chunks:
        print("⏭️ All chunks were blank/noise, skipping summarization")
        return

    # Combine all chunk texts
    combined_text = " ".join(chunk.get("text", "") for chunk in filtered_chunks)

    # Use Gemini to summarize if available
    if gemini_handler.client is not None:
        try:
            summarized_chunks = await gemini_handler.process_text_into_chunks(combined_text)

            # Preserve original timestamps but use summarized text
            if summarized_chunks and len(summarized_chunks) <= len(filtered_chunks):
                for i, summary in enumerate(summarized_chunks):
                    if i < len(filtered_chunks):
                        summary["timestamp"] = filtered_chunks[i].get("timestamp", i * 4)

                await broadcast({"type": "PLAYBACK_REPLACE_PENDING", "chunks": summarized_chunks})
                print(f"✓ Summarized {len(filtered_chunks)} chunks into {len(summarized_chunks)}")
                return
        except Exception as e:
            print(f"⚠ Summarization failed: {e}")

    # Fallback: just use simple chunking
    simple_chunks = gemini_handler.simple_chunk_text(combined_text)
    for i, chunk in enumerate(simple_chunks):
        if i < len(filtered_chunks):
            chunk["timestamp"] = filtered_chunks[i].get("timestamp", i * 4)

    await broadcast({"type": "PLAYBACK_REPLACE_PENDING", "chunks": simple_chunks})
    print(f"✓ Simple chunked {len(filtered_chunks)} into {len(simple_chunks)}")


async def start_audio_capture():
    global \
        AUDIO_CAPTURE_PROCESS, \
        current_session_chunks, \
        last_chunk_timestamp, \
        current_playback_start_time
    if AUDIO_CAPTURE_PROCESS and AUDIO_CAPTURE_PROCESS.returncode is None:
        print("ℹ︎ Audio capture is already running.")
        return

    print("▶️ Starting audio capture...")

    # Reset session state
    current_session_chunks = []
    last_chunk_timestamp = 0
    current_playback_start_time = asyncio.get_event_loop().time()

    await broadcast({"type": "STATUS", "message": "▶️ Audio capture started."})

    command = (
        "ffmpeg -f pulse -i @DEFAULT_MONITOR@ -ac 1 -ar 16000 -f s16le - "
        "| websocat --binary - ws://localhost:8765"
    )
    AUDIO_CAPTURE_PROCESS = await asyncio.create_subprocess_shell(
        command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    print(f"✓ Audio capture process started with PID: {AUDIO_CAPTURE_PROCESS.pid}")


async def stop_audio_capture():
    global AUDIO_CAPTURE_PROCESS, current_session_chunks, last_chunk_timestamp
    if AUDIO_CAPTURE_PROCESS and AUDIO_CAPTURE_PROCESS.returncode is None:
        print("⏹️ Stopping audio capture...")
        try:
            AUDIO_CAPTURE_PROCESS.terminate()
            await asyncio.wait_for(AUDIO_CAPTURE_PROCESS.wait(), timeout=5.0)
            print("✓ Audio capture process stopped.")

            # Clear session state
            current_session_chunks = []
            last_chunk_timestamp = 0

            await broadcast({"type": "STATUS", "message": "⏹️ Audio capture stopped."})
        except asyncio.TimeoutError:
            print("⚠ Audio capture process did not terminate gracefully, killing.")
            AUDIO_CAPTURE_PROCESS.kill()
        except ProcessLookupError:
            pass
        AUDIO_CAPTURE_PROCESS = None
    else:
        print("ℹ︎ Audio capture is not running.")


async def get_whisper_model():
    """Lazily loads the Whisper model."""
    global WHISPER_MODEL
    if WHISPER_MODEL:
        return WHISPER_MODEL

    async with MODEL_LOADING_LOCK:
        if WHISPER_MODEL is None:
            await broadcast({"type": "STATUS", "message": "⏳ Loading Whisper model..."})
            loop = asyncio.get_event_loop()
            try:
                WHISPER_MODEL = await loop.run_in_executor(None, whisper_handler.load_model)
                await broadcast({"type": "STATUS", "message": "✓ Whisper model loaded."})
            except Exception as e:
                print(f"✗ FATAL: Could not load Whisper model: {e}")
                import traceback

                traceback.print_exc()
                WHISPER_MODEL = False
    return WHISPER_MODEL


async def handle_audio_chunk(chunk: bytes):
    """Processes a raw audio chunk from ffmpeg."""
    global AUDIO_BUFFER, CURRENT_MEDIA_TITLE, current_player_name

    # On first chunk, try to detect the source
    if len(AUDIO_BUFFER) == 0:
        source_info = AUDIO_DETECTOR.detect_playing_source()

        if source_info:
            print(f"🔍 Detected audio source: {source_info}")
            source_type = source_info.get("type", "unknown")
            media_name = source_info.get("media_name", "")

            # Track the player for MPRIS position queries
            current_player_name = source_info.get("app_name")

            # Update current media title for transcript context
            if media_name:
                CURRENT_MEDIA_TITLE = media_name

            await broadcast(
                {
                    "type": "INFO",
                    "message": f"🔍 Detected: {source_type}"
                    + (f" - {media_name[:50]}" if media_name else ""),
                }
            )

            # Only try to download if not in live-only mode
            if not CONFIG["live_only"]:
                audio_file = await AUDIO_DOWNLOADER.download_audio(source_info)

                if audio_file:
                    await broadcast(
                        {
                            "type": "INFO",
                            "message": "📥 Downloaded full audio, transcribing...",
                        }
                    )

                    loop = asyncio.get_event_loop()

                    # Try Gemini first if in hybrid mode and available
                    if CONFIG["use_gemini"] and gemini_handler.client is not None:
                        try:
                            print("🔍 Attempting Gemini STT for full file...")
                            (
                                full_text,
                                timestamps,
                            ) = await gemini_stt_handler.transcribe_with_timestamps(audio_file)

                            if full_text and timestamps:
                                print(
                                    f"✓ Gemini transcription complete: {len(full_text)} chars, {len(timestamps)} segments"
                                )
                                await process_and_broadcast_with_timestamps(full_text, timestamps)
                                AUDIO_BUFFER.clear()
                                return
                            else:
                                print("⚠ Gemini returned empty result, falling back to Whisper")

                        except Exception as e:
                            print(f"⚠ Gemini STT failed ({e}), falling back to Whisper...")

                    # Fallback to Whisper for full file transcription
                    model = await get_whisper_model()
                    if model:
                        try:
                            full_text = await loop.run_in_executor(
                                None,
                                whisper_handler.transcribe_file,
                                audio_file,
                                None,
                            )

                            if full_text:
                                print(f"✓ Whisper transcription complete: {len(full_text)} chars")
                                await process_and_broadcast_text(full_text)
                                AUDIO_BUFFER.clear()
                                return

                        except Exception as e:
                            print(f"✗ Error transcribing full file: {e}")

    # Streaming mode: buffer chunks and transcribe periodically
    AUDIO_BUFFER.extend(chunk)

    if len(AUDIO_BUFFER) >= BUFFER_SIZE:
        chunk_to_transcribe = bytes(AUDIO_BUFFER)
        AUDIO_BUFFER.clear()

        loop = asyncio.get_event_loop()
        transcribed_text = None

        # In hybrid mode: prefer Gemini for streaming if available (better for slow CPUs)
        if CONFIG["use_gemini"]:
            if gemini_handler.client is not None:
                try:
                    await broadcast({"type": "STATUS", "message": "🧠 Transcribing with Gemini..."})
                    transcribed_text = await gemini_stt_handler.transcribe_chunk_stream(
                        chunk_to_transcribe
                    )
                    if transcribed_text:
                        print(f"🧠 Gemini Transcribed Segment: '{transcribed_text}'")
                except Exception as e:
                    print(f"⚠ Gemini streaming STT failed: {e}")
                    transcribed_text = None
            else:
                # Gemini not ready yet, notify user
                await broadcast(
                    {
                        "type": "STATUS",
                        "message": "⏳ Waiting for Gemini... (using Whisper fallback)",
                    }
                )

        # Fallback to Whisper (or use it exclusively if not in hybrid mode)
        if transcribed_text is None:
            await broadcast({"type": "STATUS", "message": "🎤 Transcribing with Whisper..."})
            model = await get_whisper_model()
            if model:
                try:
                    transcribed_text = await loop.run_in_executor(
                        None,
                        whisper_handler.transcribe_audio_chunk,
                        model,
                        chunk_to_transcribe,
                    )
                    if transcribed_text:
                        print(f"🎤 Whisper Transcribed Segment: '{transcribed_text}'")
                except Exception as e:
                    print(f"✗ Error during Whisper transcription: {e}")

        # Filter out blank audio markers and broadcast
        if transcribed_text:
            # Clean the text and check if it has meaningful content
            cleaned_text = clean_text(transcribed_text)
            if cleaned_text and not is_blank_or_noise(cleaned_text):
                await process_and_broadcast_text(cleaned_text)
            else:
                print(f"⏭️ Skipped blank/noise segment: '{transcribed_text[:50]}...'")
                await broadcast({"type": "STATUS", "message": "🔇 (silence detected)"})


async def handle_text_command(message: str):
    """Handles text-based commands."""
    try:
        data = json.loads(message)

        if data.get("type") == "STOP_STREAM":
            global AUDIO_BUFFER
            if len(AUDIO_BUFFER) > 0:
                print("ℹ︎ Flushing audio buffer...")
                AUDIO_BUFFER.clear()
            return

    except json.JSONDecodeError:
        if message.strip():
            print(f"📥 Received text for translation: '{message.strip()[:70]}...'")
            await process_and_broadcast_text(message.strip())


async def handle_playback_pause():
    """Handle pause command from frontend."""
    global is_paused, paused_at_time, current_playback_start_time

    if current_playback_start_time and not is_paused:
        paused_at_time = asyncio.get_event_loop().time() - current_playback_start_time
        is_paused = True
        print(f"⏸️ Playback paused at {paused_at_time:.2f}s")
        await broadcast({"type": "PLAYBACK_PAUSE"})


async def handle_playback_resume():
    """Handle resume command from frontend."""
    global is_paused, current_playback_start_time, paused_at_time

    if is_paused:
        current_playback_start_time = asyncio.get_event_loop().time() - paused_at_time
        is_paused = False
        print(f"▶️ Playback resumed from {paused_at_time:.2f}s")
        await broadcast({"type": "PLAYBACK_RESUME"})


async def handle_playback_seek(time: float):
    """Handle seek command from frontend."""
    global current_playback_start_time, paused_at_time, is_paused

    if is_paused:
        paused_at_time = time
    else:
        current_playback_start_time = asyncio.get_event_loop().time() - time

    print(f"⏩ Seeked to {time:.2f}s")
    await broadcast({"type": "PLAYBACK_SEEK", "time": time})


async def process_and_broadcast_with_timestamps(text: str, timestamps: list):
    """Process text with timestamps from Gemini STT."""
    global current_playback_start_time, is_paused, paused_at_time

    await broadcast({"type": "INFO", "message": "🧠 Processing transcription with timestamps..."})

    try:
        # Convert timestamps to chunks format
        chunks = []
        for i, segment in enumerate(timestamps):
            chunks.append(
                {
                    "text": segment.get("text", ""),
                    "timestamp": segment.get("start", i * 3),  # Use start time or estimate
                }
            )

        # Initialize playback state
        current_playback_start_time = asyncio.get_event_loop().time()
        is_paused = False
        paused_at_time = 0

        await broadcast(
            {
                "type": "PLAYBACK_QUEUE",
                "queue": chunks,
                "start_time": current_playback_start_time,
            }
        )

        # Add to transcript buffer
        async with TRANSCRIPT_BUFFER_LOCK:
            for chunk in chunks:
                TRANSCRIPT_BUFFER.append(chunk["text"])

        print(f"🚀 Sent timestamped playback queue with {len(chunks)} chunks.")

    except Exception as e:
        print(f"⚠ Error processing timestamps: {e}")
        await broadcast({"type": "ERROR", "message": str(e)})


async def process_and_broadcast_text(text: str):
    """Orchestrates the text-to-sign pipeline and broadcasts results."""
    global \
        current_playback_start_time, \
        is_paused, \
        paused_at_time, \
        current_session_chunks, \
        last_chunk_timestamp, \
        current_player_name

    # Early exit if text is blank/noise (extra safeguard)
    if is_blank_or_noise(text):
        print(f"⏭️ Skipping blank text in process_and_broadcast_text")
        return

    # Clean the text before processing
    text = clean_text(text)
    if not text:
        return

    # Export text for Waybar
    try:
        with open("/tmp/omasign_caption.txt", "w") as f:
            f.write(text[:80] + "..." if len(text) > 80 else text)
    except Exception as e:
        print(f"⚠ Failed to write caption file: {e}")

    try:
        # Use Gemini for chunking if enabled, otherwise use simple chunking
        if CONFIG["use_gemini"]:
            chunks = await gemini_handler.process_text_into_chunks(text)
        else:
            chunks = gemini_handler.simple_chunk_text(text)

        # Try to get current media position from MPRIS
        media_position = AUDIO_DETECTOR.get_playback_position(current_player_name)

        # If this is the first chunk, initialize timing
        if current_playback_start_time is None:
            current_playback_start_time = asyncio.get_event_loop().time()
            is_paused = False
            paused_at_time = 0

            # Use MPRIS position if available, otherwise start at 0
            if media_position is not None:
                last_chunk_timestamp = media_position
                print(f"📍 Using MPRIS position: {media_position:.1f}s")
            else:
                last_chunk_timestamp = 0

            # First chunk uses current position
            for chunk in chunks:
                chunk["timestamp"] = last_chunk_timestamp
                last_chunk_timestamp += 4
                current_session_chunks.append(chunk)

            await broadcast(
                {
                    "type": "PLAYBACK_QUEUE",
                    "queue": current_session_chunks,
                    "start_time": current_playback_start_time,
                }
            )
            print(
                f"🚀 Started playback queue with {len(chunks)} chunks at t={current_session_chunks[0]['timestamp']:.1f}s"
            )
        else:
            # For subsequent chunks, try to use MPRIS position for better sync
            if media_position is not None:
                # Only update if MPRIS position is ahead of our last timestamp
                # This prevents going backwards
                if media_position > last_chunk_timestamp - 4:
                    last_chunk_timestamp = media_position
                    print(f"📍 Synced to MPRIS position: {media_position:.1f}s")

            for chunk in chunks:
                chunk["timestamp"] = last_chunk_timestamp
                last_chunk_timestamp += 4
                current_session_chunks.append(chunk)

            await broadcast({"type": "PLAYBACK_APPEND", "chunks": chunks})
            print(
                f"➕ Appended {len(chunks)} chunks at t={chunks[0]['timestamp']:.1f}s (total: {len(current_session_chunks)})"
            )

        # Add to transcript buffer
        async with TRANSCRIPT_BUFFER_LOCK:
            TRANSCRIPT_BUFFER.append(text)

    except Exception as e:
        print(f"⚠ Error in text translation pipeline: {e}")
        await broadcast({"type": "ERROR", "message": str(e)})


async def main():
    print("=" * 60)
    print("🚀 Starting OmaSign Daemon v1.1.0 on ws://localhost:8765")
    print("=" * 60)

    # Load configuration
    load_config()

    # Initialize Waybar caption file
    try:
        with open("/tmp/omasign_caption.txt", "w") as f:
            f.write("OmaSign")
    except Exception as e:
        print(f"⚠ Failed to initialize caption file: {e}")

    server = await websockets.serve(handler, "localhost", 8765)

    print("✓ Websocket server is now listening")
    print(f"📡 Config: live_only={CONFIG['live_only']}, use_gemini={CONFIG['use_gemini']}")
    print("⏳ Initializing AI services in the background...")

    # Initialize Gemini (shared by both translation and STT) if enabled
    if CONFIG["use_gemini"]:
        gemini_handler.ensure_init_started()

    await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("✓ Daemon shutting down...")
