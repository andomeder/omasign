import asyncio
import json
from pathlib import Path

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
            await websocket.send(
                json.dumps({"type": "INFO", "message": "OmaSign Hub Connected."})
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


async def start_audio_capture():
    global AUDIO_CAPTURE_PROCESS, current_session_chunks, last_chunk_timestamp, current_playback_start_time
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
            await broadcast(
                {"type": "STATUS", "message": "⏳ Loading Whisper model..."}
            )
            loop = asyncio.get_event_loop()
            try:
                WHISPER_MODEL = await loop.run_in_executor(
                    None, whisper_handler.load_model
                )
                await broadcast(
                    {"type": "STATUS", "message": "✓ Whisper model loaded."}
                )
            except Exception as e:
                print(f"✗ FATAL: Could not load Whisper model: {e}")
                import traceback

                traceback.print_exc()
                WHISPER_MODEL = False
    return WHISPER_MODEL


async def handle_audio_chunk(chunk: bytes):
    """Processes a raw audio chunk from ffmpeg."""
    global AUDIO_BUFFER

    # On first chunk, try to detect the source
    if len(AUDIO_BUFFER) == 0:
        source_info = AUDIO_DETECTOR.detect_playing_source()

        if source_info:
            print(f"🔍 Detected audio source: {source_info}")
            await broadcast(
                {
                    "type": "INFO",
                    "message": f"🔍 Detected: {source_info.get('type', 'unknown')}",
                }
            )

            # Try to download full audio if possible
            audio_file = await AUDIO_DOWNLOADER.download_audio(source_info)

            if audio_file:
                await broadcast(
                    {
                        "type": "INFO",
                        "message": "📥 Downloaded full audio, transcribing...",
                    }
                )

                loop = asyncio.get_event_loop()

                # Try Gemini first, then fall back to Whisper
                try:
                    print("🔍 Attempting Gemini STT...")
                    full_text, timestamps = (
                        await gemini_stt_handler.transcribe_with_timestamps(audio_file)
                    )

                    if full_text and timestamps:
                        print(
                            f"✓ Gemini transcription complete: {len(full_text)} chars, {len(timestamps)} segments"
                        )
                        await process_and_broadcast_with_timestamps(
                            full_text, timestamps
                        )
                        AUDIO_BUFFER.clear()
                        return
                    else:
                        print("⚠ Gemini returned empty result, falling back to Whisper")

                except Exception as e:
                    print(f"⚠ Gemini STT failed ({e}), falling back to Whisper...")

                # Fallback to Whisper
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
                            print(
                                f"✓ Whisper transcription complete: {len(full_text)} chars"
                            )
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

        # Try Gemini for streaming, fall back to Whisper
        loop = asyncio.get_event_loop()

        try:
            transcribed_text = await gemini_stt_handler.transcribe_chunk_stream(
                chunk_to_transcribe
            )
            if transcribed_text:
                print(f"🎤 Gemini Transcribed Segment: '{transcribed_text}'")
                await process_and_broadcast_text(transcribed_text)
                return
        except Exception as e:
            print(f"⚠ Gemini streaming failed, using Whisper: {e}")

        # Fallback to Whisper for streaming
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
                    await process_and_broadcast_text(transcribed_text)

            except Exception as e:
                print(f"✗ Error during audio transcription: {e}")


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

    await broadcast(
        {"type": "INFO", "message": "🧠 Processing transcription with timestamps..."}
    )

    try:
        # Convert timestamps to chunks format
        chunks = []
        for i, segment in enumerate(timestamps):
            chunks.append(
                {
                    "text": segment.get("text", ""),
                    "timestamp": segment.get(
                        "start", i * 3
                    ),  # Use start time or estimate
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

        print(f"🚀 Sent timestamped playback queue with {len(chunks)} chunks.")

    except Exception as e:
        print(f"⚠ Error processing timestamps: {e}")
        await broadcast({"type": "ERROR", "message": str(e)})


async def process_and_broadcast_text(text: str):
    """Orchestrates the text-to-sign pipeline and broadcasts results."""
    # Export text for Waybar
    try:
        with open("/tmp/omasign_caption.txt", "w") as f:
            f.write(text[:80] + "..." if len(text) > 80 else text)
    except Exception as e:
        print(f"⚠ Failed to write caption file: {e}")
    """Orchestrates the text-to-sign pipeline and broadcasts results."""
    # Export text for Waybar
    try:
        with open("/tmp/omasign_caption.txt", "w") as f:
            f.write(text[:80] + "..." if len(text) > 80 else text)
    except Exception as e:
        print(f"⚠ Failed to write caption file: {e}")
    """Orchestrates the text-to-sign pipeline and broadcasts results."""
    global current_playback_start_time, is_paused, paused_at_time, current_session_chunks, last_chunk_timestamp

    try:
        chunks = await gemini_handler.process_text_into_chunks(text)

        # If this is the first chunk, initialize timing
        if current_playback_start_time is None:
            current_playback_start_time = asyncio.get_event_loop().time()
            is_paused = False
            paused_at_time = 0

            # First chunk always starts at 0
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
            print(f"🚀 Started playback queue with {len(chunks)} chunks.")
        else:
            # Just append sequentially - don't skip ahead
            # The frontend will handle playback timing
            for chunk in chunks:
                chunk["timestamp"] = last_chunk_timestamp
                last_chunk_timestamp += 4
                current_session_chunks.append(chunk)

            await broadcast({"type": "PLAYBACK_APPEND", "chunks": chunks})
            print(
                f"➕ Appended {len(chunks)} chunks at t={chunks[0]['timestamp']:.1f}s (total: {len(current_session_chunks)})"
            )

    except Exception as e:
        print(f"⚠ Error in text translation pipeline: {e}")
        await broadcast({"type": "ERROR", "message": str(e)})


async def main():
    print("=" * 60)
    print("🚀 Starting OmaSign Daemon on ws://localhost:8765")
    print("=" * 60)

    server = await websockets.serve(handler, "localhost", 8765)

    print("✓ Websocket server is now listening")
    print("⏳ Initializing AI services in the background...")

    # Initialize Gemini (shared by both translation and STT)
    gemini_handler.ensure_init_started()

    await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("✓ Daemon shutting down...")
