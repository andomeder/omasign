from whisper_cpp import Whisper


def load_model():
    """Loads the Whisper C++ model into memory. THIS IS A BLOCKING CALL."""
    print(
        "⏳ [Whisper] Loading model (base.en)... This can take a few minutes on first run."
    )
    model = Whisper(model_path="base.en.bin")
    print("✓ [Whisper] Model loaded successfully.")
    return model


def transcribe_audio_file(model: Whisper, file_path: str) -> dict:
    """Transcribes an audio file using the loaded model."""
    if not model:
        raise Exception("Whisper model is not loaded.")

    print(f"🎤 [Whisper] Transcribing file: {file_path}")
    # The 'result' object is a dictionary-like structure.
    result = model.transcribe(file_path, a_lot_of_other_parameters=False)
    print("✓ [Whisper] Transcription complete.")
    return result
