import asyncio
import json
from pathlib import Path

import numpy as np
import websockets
from stt import whisper_handler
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
                try:
                    data = json.loads(message)
                    command_type = data.get("type")

                    # Handle both old SCREAMING_CASE and new camelCase for compatibility
                    if command_type in ("START_AUDIO_CAPTURE", "StartAudioCapture"):
                        await start_audio_capture()
                    elif command_type in ("STOP_AUDIO_CAPTURE", "StopAudioCapture"):
                        await stop_audio_capture()
                    else:
                        print(f"ℹ︎ Received unknown JSON command type: {command_type}")

                    continue  # Skip to the next message after handling a command

                except json.JSONDecodeError:
                    # If it's not JSON, it must be raw data (audio or text)
                    if isinstance(message, bytes):
                        await handle_audio_chunk(message)
                    elif isinstance(message, str) and message.strip():
                        await handle_text_command(message)
                    else:
                        print(
                            "ℹ︎ Received an empty or non-JSON string message. Ignoring."
                        )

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
    global AUDIO_CAPTURE_PROCESS
    if AUDIO_CAPTURE_PROCESS and AUDIO_CAPTURE_PROCESS.returncode is None:
        print("ℹ︎ Audio capture is already running.")
        return

    print("▶️ Starting audio capture...")
    await broadcast({"type": "STATUS", "message": "▶️ Audio capture started."})

    command = (
        "ffmpeg -f pulse -i @DEFAULT_MONITOR@ -ac 1 -ar 16000 -f s16le - "
        "| websocat --binary - ws://localhost:8765"
    )
    AUDIO_CAPTURE_PROCESS = await asyncio.create_subprocess_shell(
        command, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    print(f"✓ Audio capture process started with PID: {AUDIO_CAPTURE_PROCESS.pid}")
    # We can optionally monitor stderr in a separate task if needed
    # asyncio.create_task(log_stderr(AUDIO_CAPTURE_PROCESS.stderr))


async def stop_audio_capture():
    global AUDIO_CAPTURE_PROCESS
    if AUDIO_CAPTURE_PROCESS and AUDIO_CAPTURE_PROCESS.returncode is None:
        print("⏹️ Stopping audio capture...")
        try:
            AUDIO_CAPTURE_PROCESS.terminate()
            await asyncio.wait_for(AUDIO_CAPTURE_PROCESS.wait(), timeout=5.0)
            print("✓ Audio capture process stopped.")
            await broadcast({"type": "STATUS", "message": "⏹️ Audio capture stopped."})
        except asyncio.TimeoutError:
            print("⚠ Audio capture process did not terminate gracefully, killing.")
            AUDIO_CAPTURE_PROCESS.kill()
        except ProcessLookupError:
            pass  # Process was already gone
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
                    {
                        "type": "STATUS",
                        "message": "✓ Whisper model loaded.",
                    }
                )
            except Exception as e:
                print(f"✗ FATAL: Could not load Whisper model: {e}")
                import traceback

                traceback.print_exc()
                WHISPER_MODEL = False
    return WHISPER_MODEL


async def handle_audio_chunk(chunk: bytes):
    """
    Processes a raw audio chunk from ffmpeg.
    Process:
    1. Try to detect the audio source
    2. If it's a downloadable source (YouTube), download and transcribe the full file
    3. Otherwise, buffer chunks and transcribe in batches for real-time processing
    """
    global AUDIO_BUFFER

    model = await get_whisper_model()
    if not model:
        return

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
                # We got the full audio! Transcribe it all at once
                await broadcast(
                    {
                        "type": "INFO",
                        "message": "📥 Downloaded full audio, transcribing...",
                    }
                )

                loop = asyncio.get_event_loop()

                # Transcribe with callback for progress
                def segment_callback(segment):
                    text = segment.text.strip()
                    if text:
                        print(f"🎤 Segment: '{text}'")
                        # We'll batch these and send them together

                try:
                    full_text = await loop.run_in_executor(
                        None,
                        whisper_handler.transcribe_file,
                        audio_file,
                        segment_callback,
                    )

                    if full_text:
                        print(f"✓ Full transcription complete: {len(full_text)} chars")
                        await process_and_broadcast_text(full_text)
                        # Clear buffer since we transcribed the whole thing
                        AUDIO_BUFFER.clear()
                        return

                except Exception as e:
                    print(f"✗ Error transcribing full file: {e}")
                    # Fall through to streaming mode

    # Streaming mode: buffer chunks and transcribe periodically
    AUDIO_BUFFER.extend(chunk)

    # When buffer is full enough, transcribe it
    if len(AUDIO_BUFFER) >= BUFFER_SIZE:
        chunk_to_transcribe = bytes(AUDIO_BUFFER)
        AUDIO_BUFFER.clear()

        loop = asyncio.get_event_loop()
        try:
            transcribed_text = await loop.run_in_executor(
                None, whisper_handler.transcribe_audio_chunk, model, chunk_to_transcribe
            )

            if transcribed_text:
                print(f"🎤 Transcribed Segment: '{transcribed_text}'")
                await process_and_broadcast_text(transcribed_text)

        except Exception as e:
            print(f"✗ Error during audio transcription: {e}")


async def handle_text_command(message: str):
    """Handles text-based commands, like from wl-paste or JSON commands."""
    try:
        data = json.loads(message)

        # Handle special commands
        if data.get("type") == "STOP_STREAM":
            # Flush any remaining audio buffer
            global AUDIO_BUFFER
            if len(AUDIO_BUFFER) > 0:
                print("ℹ︎ Flushing audio buffer...")
                AUDIO_BUFFER.clear()
            return

        # Handle other JSON commands here

    except json.JSONDecodeError:
        # Assume raw text is for translation
        if message.strip():
            print(f"📥 Received text for translation: '{message.strip()[:70]}...'")
            await process_and_broadcast_text(message.strip())


async def process_and_broadcast_text(text: str):
    """Orchestrates the text-to-sign pipeline and broadcasts results."""
    await broadcast({"type": "INFO", "message": "🧠 Processing text..."})
    try:
        # Process text into chunks
        chunks = await gemini_handler.process_text_into_chunks(text)

        # TODO: Get pose URLs
        await broadcast({"type": "PLAYBACK_QUEUE", "queue": chunks})
        print(f"🚀 Sent playback queue with {len(chunks)} chunks.")

    except Exception as e:
        print(f"⚠ Error in text translation pipeline: {e}")
        await broadcast({"type": "ERROR", "message": str(e)})


async def main():
    print("=" * 60)
    print("🚀 Starting OmaSign Daemon on ws://localhost:8765")
    print("=" * 60)

    # Start the server immediately
    server = await websockets.serve(handler, "localhost", 8765)

    print("✓ Websocket server is now listening")
    print("⏳ Initializing AI services in the background...")

    # Kick off Gemini initialization in background
    gemini_handler.ensure_init_started()

    # Keep server running forever
    await asyncio.Future()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("✓ Daemon shutting down...")
