import asyncio
import json
import time

import websockets
from translation import gemini_handler
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

# -- Global State --
CLIENTS = set()
WHISPER_MODEL = None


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
        # Create a task for each send operation
        tasks = [client.send(message_json) for client in CLIENTS]
        await asyncio.gather(*tasks, return_exceptions=True)


async def handler(websocket):
    """The main websocket handler, receives messages from clients."""
    await register(websocket)
    try:
        try:
            # Get the request path - handle both old and new websockets api
            request_path = (
                websocket.request.path
                if hasattr(websocket, "request")
                else getattr(websocket, "path", "/")
            )
        except AttributeError:
            request_path = "/"

        # Send a welcome message if it's a persistent client (like the TUI)
        if request_path == "/":
            # Send welcome message to client
            await websocket.send(
                json.dumps({"type": "INFO", "message": "OmaSign Hub Connected."})
            )

        # Listen for incoming messages from scripts
        async for message in websocket:
            try:
                # Assume any raw text message from a script is for translation
                if isinstance(message, str) and message.strip():
                    # The message from wl-paste comes in as raw text
                    # Treat any non-JSON message a a text translation request
                    preview = message[:70] if len(message) > 70 else message
                    print(f"📥 Received raw text for translation: {preview}...")
                    await process_and_broadcast_text(message)
                else:
                    # This handles empty messages or non-string messages gracefully
                    print("ℹ️ Received an empty or invalid message. Ignoring.")

            except Exception as e:
                print(f"✗ Error processing message: {e}")
    except (ConnectionClosedError, ConnectionClosedOK):
        # expected when a script like websocat disconnects.
        print("ℹ️ Script client disconnected gracefully.")
    except websockets.exceptions.InvalidMessage as e:
        # websocat disconnects abruptly after sending data
        print("ℹ️ Quick script client disconnect (message already processed)")
    except Exception as e:
        print(f"✗ An unexpected error occurred in the handler: {e}")
        import traceback

        traceback.print_exc()
    finally:
        await unregister(websocket)


# New function  for the translation logic
async def process_and_broadcast_text(text: str):
    """Orchestrates the text-to-sign pipeline and broadcasts results."""
    await broadcast({"type": "INFO", "message": f"🧠 Processing text..."})
    try:
        # FFOr now, simple chunking and the sign.mt url directly
        chunks = await gemini_handler.process_text_into_chunks(text)

        # TODO: get pose URLs
        await broadcast({"type": "PLAYBACK_QUEUE", "queue": chunks})
        print(f"🚀 Sent playback queue with {len(chunks)} chunks.")

    except Exception as e:
        print(f"⚠ Error in text translation pipeline: {e}")
        await broadcast({"type": "ERROR", "message": str(e)})


async def main():
    # Start the websocket server first, before doing any slow initialization
    print("=" * 60)
    print("🚀 Starting OmaSign Daemon on ws://localhost:8765")
    print("=" * 60)

    # Start the server immediately so port check passes
    server = await websockets.serve(handler, "localhost", 8765)

    print("✓ Websocket server is now listening")
    print("⏳ Initializing AI services in the background...")

    # Kick off Gemini initialization in background (non-blocking)
    gemini_handler.ensure_init_started()

    # keep server running forever
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
