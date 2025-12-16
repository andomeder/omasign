import os
import ctypes
from pathlib import Path
from typing import Callable, Optional

# --- OpenBLAS Fix for Arch/Linux ---
# Forcefully load OpenBLAS into global namespace before importing pywhispercpp
# This fixes "undefined symbol: cblas_sgemm" on systems where the wheel expects
# global BLAS symbols (like Arch Linux).
if os.path.exists("/usr/lib/libopenblas.so"):
    try:
        ctypes.CDLL("/usr/lib/libopenblas.so", mode=ctypes.RTLD_GLOBAL)
    except Exception as e:
        print(f"⚠ [Whisper] Failed to preload OpenBLAS: {e}")
# -----------------------------------

import numpy as np
from pywhispercpp.model import Model


class WhisperHandler:
    """Manages Whisper model and transcription."""

    def __init__(self):
        self.model: Optional[Model] = None
        self.model_name = "base.en"
        self.model_path = Path.home() / ".local" / "share" / "pywhispercpp" / "models"

    def load_model(self) -> Model:
        """Loads the Whisper model. THIS IS A BLOCKING CALL."""
        if self.model is not None:
            return self.model

        print(f"⏳ [Whisper] Loading model ({self.model_name})...")
        print(f"📁 [Whisper] Model cache directory: {self.model_path}")

        # Ensure cache directory exists
        self.model_path.mkdir(parents=True, exist_ok=True)

        # Check if model file exists
        model_file = self.model_path / f"ggml-{self.model_name}.bin"
        if model_file.exists():
            print(f"✓ [Whisper] Found existing model at: {model_file}")
        else:
            print(f"⚠ [Whisper] Model not found at {model_file}")
            print("⏳ [Whisper] Will download model - this may take a few minutes...")

        try:
            print(f"🔧 [Whisper] Initializing model with {4} threads...")

            self.model = Model(
                self.model_name,
                print_realtime=False,
                print_progress=False,  # Model is already downloaded, no need for progress
                n_threads=4,
            )

            print("✓ [Whisper] Model loaded successfully.")
            return self.model

        except Exception as e:
            print(f"✗ [Whisper] FATAL ERROR loading model: {e}")
            print(f"✗ [Whisper] Model path attempted: {model_file}")
            print(f"✗ [Whisper] Try manually downloading from:")
            print(f"   https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin")
            print(f"   to: {model_file}")
            raise

    def transcribe_file(self, audio_file: Path, callback: Optional[Callable] = None) -> str:
        """
        Transcribe a complete audio file.
        If callback is provided, it will be called for each segment.
        """
        if self.model is None:
            self.load_model()

        print(f"🎤 [Whisper] Transcribing file: {audio_file}")

        segments = self.model.transcribe(str(audio_file), new_segment_callback=callback)

        # Combine all segments into full text
        full_text = " ".join(segment.text.strip() for segment in segments)

        print(f"✓ [Whisper] Transcription complete: {len(full_text)} characters")
        return full_text

    def transcribe_stream_chunk(self, audio_chunk: bytes) -> Optional[str]:
        """
        Transcribe a streaming audio chunk.
        Note: This is not ideal for real-time. Better to buffer and transcribe larger chunks.
        """
        if self.model is None:
            self.load_model()

        try:
            # Convert raw bytes to numpy array
            # Assuming 16-bit PCM mono at 16kHz (matching ffmpeg output)
            audio_np = np.frombuffer(audio_chunk, dtype=np.int16).astype(np.float32) / 32768.0

            # Only transcribe if we have enough audio (at least 1 second)
            min_samples = 16000  # 1 second at 16kHz
            if len(audio_np) < min_samples:
                return None

            # Transcribe the chunk
            segments = self.model.transcribe(audio_np)

            if segments:
                text = " ".join(segment.text.strip() for segment in segments)
                if text:
                    return text

        except Exception as e:
            print(f"✗ [Whisper] Error transcribing chunk: {e}")

        return None


# Global instance
_handler = WhisperHandler()


def load_model():
    """Load the Whisper model (blocking call)."""
    return _handler.load_model()


def transcribe_file(audio_file: Path, callback: Optional[Callable] = None) -> str:
    """Transcribe a complete audio file."""
    return _handler.transcribe_file(audio_file, callback)


def transcribe_audio_chunk(model, audio_chunk: bytes) -> Optional[str]:
    """
    Transcribe a streaming audio chunk.
    Note: 'model' parameter kept for compatibility but not used.
    """
    return _handler.transcribe_stream_chunk(audio_chunk)


# Compatibility functions for old API
def start_stream(model):
    """Compatibility function - no-op for pywhispercpp."""
    pass


def stop_stream():
    """Compatibility function - no-op for pywhispercpp."""
    return None
