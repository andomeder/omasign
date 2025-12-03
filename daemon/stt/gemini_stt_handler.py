import asyncio
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# Import the shared client from gemini_handler
from translation import gemini_handler


async def transcribe_with_timestamps(
    audio_file: Path,
) -> Tuple[Optional[str], Optional[List[Dict]]]:
    """
    Transcribe audio file using Gemini with timestamps.
    Reuses the client from gemini_handler.

    Returns (full_text, timestamps_list)

    timestamps_list format:
    [
        {"start": 0.0, "end": 2.5, "text": "Hello world"},
        {"start": 2.5, "end": 5.0, "text": "This is a test"},
        ...
    ]
    """
    # Check if gemini_handler's client is ready
    if gemini_handler.client is None:
        if gemini_handler._init_task and not gemini_handler._init_task.done():
            print("🔄 [Gemini STT] Waiting for shared Gemini client...")
            await gemini_handler.wait_for_init(timeout=10.0)

        if gemini_handler.client is None:
            print("⚠ [Gemini STT] Shared client not available, cannot transcribe")
            return None, None

    print(f"🎤 [Gemini STT] Transcribing file with timestamps: {audio_file}")

    try:
        loop = asyncio.get_event_loop()

        # Run the transcription in a thread pool to avoid blocking
        def _sync_transcribe():
            print(f"📤 [Gemini STT] Uploading audio file...")

            # Upload file using the shared client
            myfile = gemini_handler.client.files.upload(file=str(audio_file))

            print(f"🧠 [Gemini STT] Processing with Gemini 2.0 Flash...")

            # Use the uploaded file in generate_content
            response = gemini_handler.client.models.generate_content(
                model="gemini-2.0-flash-exp",
                contents=[
                    'Transcribe this audio precisely. For each segment of speech, provide the start time in seconds, end time in seconds, and the text spoken. Format as JSON array with no markdown: [{"start": 0.0, "end": 2.5, "text": "spoken words"}, ...]',
                    myfile,
                ],
            )

            # Clean up uploaded file
            try:
                gemini_handler.client.files.delete(name=myfile.name)
            except:
                pass

            return response.text

        # Run in executor
        response_text = await loop.run_in_executor(None, _sync_transcribe)

        # Parse the response
        import json
        import re

        # Clean up markdown if present
        response_text = response_text.strip()
        response_text = re.sub(r"```json\s*", "", response_text)
        response_text = re.sub(r"```\s*$", "", response_text)

        # Try to extract JSON from response
        json_match = re.search(r"\[[\s\S]*\]", response_text)
        if json_match:
            timestamps = json.loads(json_match.group(0))

            # Build full text from timestamps
            full_text = " ".join(segment.get("text", "") for segment in timestamps)

            print(
                f"✓ [Gemini STT] Transcribed {len(timestamps)} segments, {len(full_text)} chars"
            )
            return full_text, timestamps
        else:
            # If no JSON found, treat entire response as text
            print(f"⚠ [Gemini STT] No timestamps found, using full response as text")
            return response_text.strip(), None

    except Exception as e:
        print(f"✗ [Gemini STT] Transcription failed: {e}")
        import traceback

        traceback.print_exc()
        return None, None


async def transcribe_chunk_stream(audio_chunk: bytes) -> Optional[str]:
    """
    Transcribe a streaming audio chunk using Gemini.
    Reuses the client from gemini_handler.
    For live streaming, we don't get timestamps.
    """
    # Check if shared client is ready
    if gemini_handler.client is None:
        return None

    try:
        loop = asyncio.get_event_loop()

        def _sync_transcribe_chunk():
            # Save chunk to temporary WAV file
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = tmp.name

                # Write raw PCM as WAV using ffmpeg
                process = subprocess.run(
                    [
                        "ffmpeg",
                        "-f",
                        "s16le",  # Input format: 16-bit PCM
                        "-ar",
                        "16000",  # Sample rate
                        "-ac",
                        "1",  # Mono
                        "-i",
                        "pipe:0",  # Input from stdin
                        "-y",  # Overwrite
                        tmp_path,
                    ],
                    input=audio_chunk,
                    capture_output=True,
                    timeout=5,
                )

                if process.returncode != 0:
                    print(f"⚠ [Gemini STT] FFmpeg conversion failed")
                    return None

            try:
                # Upload the temporary WAV file using shared client
                myfile = gemini_handler.client.files.upload(file=tmp_path)

                # Transcribe
                response = gemini_handler.client.models.generate_content(
                    model="gemini-2.0-flash-exp",
                    contents=[
                        "Transcribe this audio. Provide only the transcribed text, nothing else.",
                        myfile,
                    ],
                )

                # Clean up
                gemini_handler.client.files.delete(name=myfile.name)
                os.unlink(tmp_path)

                return response.text.strip()

            except Exception as e:
                print(f"⚠ [Gemini STT] Chunk transcription error: {e}")
                try:
                    os.unlink(tmp_path)
                except:
                    pass
                return None

        return await loop.run_in_executor(None, _sync_transcribe_chunk)

    except Exception as e:
        print(f"✗ [Gemini STT] Stream chunk failed: {e}")
        return None


# Compatibility functions for the app.py
def ensure_init_started():
    """No-op since we're using gemini_handler's initialization."""
    pass


async def wait_for_init(timeout=None):
    """Wait for the shared client to initialize."""
    return await gemini_handler.wait_for_init(timeout)
