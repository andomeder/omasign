import asyncio
import json
import os
import time

# -- Module-level state (lazy init) --
client = None
model = None
_init_task = None
_init_lock = asyncio.Lock()


async def _async_init():
    """Asynchronous lazy initialization that rus in the background."""
    global client, model

    print("⏳ [Gemini] Startng Google GenAI SDK initialization in background...")
    start_time = time.time()

    try:
        # Import and initialize in a thread pool to avoid blocking
        loop = asyncio.get_event_loop()

        def _sync_init():
            from google import genai

            c = genai.Client()
            m = c.models.get(model="gemini-2.5-flash-lite")
            return c, m

        client, model = await loop.run_in_executor(None, _sync_init)

        elapsed = time.time() - start_time
        print(f"✓ [Gemini] Gemini SDK initialized successfully {elapsed:.2f}s")
        print(" AI-powered chunking is now available!")
        return True

    except Exception as e:
        elapsed = time.time() - start_time
        print(f"⚠ Gemini SDK initialization failed ({elapsed:.2f}s): {e}")
        print("  Continuing with simple fallback chunking.")
        return False


def ensure_init_started():
    """Ensures initialization has been started (call this early)."""
    global _init_task
    if _init_task is None:
        _init_task = asyncio.create_task(_async_init())


async def wait_for_init(timeout=None):
    """Waits for initialization to complete (optional)."""
    global _init_task
    if _init_task is None:
        return False

    try:
        if timeout:
            await asyncio.wait_for(_init_task, timeout=timeout)
        else:
            await _init_task
        return model is not None
    except asyncio.TimeoutError:
        print(f"⚠ Gemini SDK initialization timed out, continuing with fallback.")
        return False


# -- Fallback chunking --
def simple_chunk_text(text: str) -> list[dict]:
    """A reliable, non-AI fallback for chunking text."""
    # Split by sentences, handle newlines as potential breaks.
    sentences = text.replace("\n", ". ").split(".")
    chunks = []
    current_chunk_text = []
    char_count = 0
    timestamp_counter = 0  # simple counter for ordering TODO: make this configurable and better

    for sentence in sentences:
        sentence = sentence.strip()
        if not sentence:
            continue

        # Start a new chunk if the current one is getting too long
        if char_count + len(sentence) > 100:  # Max ~100 chars per chunk
            if current_chunk_text:
                chunks.append(
                    {
                        "timestamp": timestamp_counter,
                        "text": " ".join(current_chunk_text) + ".",
                    }
                )
                timestamp_counter += 1
                current_chunk_text = []
                char_count = 0

        current_chunk_text.append(sentence)
        char_count += len(sentence)

    # Add any remaining sentences as the last chunk
    if current_chunk_text:
        chunks.append({"timestamp": timestamp_counter, "text": " ".join(current_chunk_text) + "."})

    return chunks


# Main async function for the translation pipeline
async def process_text_into_chunks(text: str) -> list[dict]:
    """
    Takes a string of text, uses Gemini to get timed chunks,
    and falls back to simple chunking on failure or if the model is not available.

    Always returns chunks - will use simple fallback if Gemini isn't ready yet.
    """
    if model is None or client is None:
        if _init_task and not _init_task.done():
            print("🔄 Gemini still initializing, using simple chunking for now...")
        else:
            print("⚠ Gemini not available, using simple chunking for now...")
        return simple_chunk_text(text)

    print("🧠 Sending text to Gemini for smart chunking...")
    prompt = f"""
        Analyze the following text. Break it down into short, logical chunks suitable for sign language translation.
        Each chunk should be a complete idea but kept very brief.
        Return ONLY a valid JSON array of objects. Each object must have a "timestamp" (an integer, representing playback order starting from 0) and a "text" (the simplified chunk).
        
        Example:
        Input: "Hello world. This is a test of the system, which is very cool."
        Output: [{{"timestamp": 0, "text": "Hello world."}}, {{"timestamp": 1, "text": "This is a system test."}}, {{"timestamp": 2, "text": "It is very cool."}}]

        Text to process:
        "{text}"
    """

    try:
        # Use the async client for better performance
        async_client = client.aio.models
        response = await async_client.generate_content(
            model="gemini-2.5-flash-lite",
            contents=prompt,
        )

        if response.text is None:
            print("⚠ Gemini returned empty response, using simple chunking")
            return simple_chunk_text(text)

        response_text = response.text.strip().replace("```json", "").replace("```", "")
        parsed_json = json.loads(response_text)
        print(f"✓ Gemini returned {len(parsed_json)} chunks.")
        return parsed_json
    except Exception as e:
        print(f"✗ Gemini processing failed: {e}. Falling back to simple chunking.")
        return simple_chunk_text(text)
