"""
Transcription module using Yandex Cloud SpeechKit.

Handles large audio files by splitting into chunks < 4MB (Yandex API limit),
transcribing each chunk, then joining the results.
"""

import os
import json
import time
import math
import base64
import subprocess
import requests


YANDEX_STT_URL = "https://transcribe.api.cloud.yandex.net/speech/stt/v2/longRunningRecognize"
YANDEX_OPERATIONS_URL = "https://operation.api.cloud.yandex.net/operations"

# Yandex gRPC limit is ~4MB. We keep chunks under 3.5MB to be safe.
MAX_CHUNK_BYTES = 3_500_000
# At 16kHz mono 16-bit PCM: 32000 bytes/sec → 3.5MB ≈ 109 seconds
CHUNK_DURATION_SEC = 105


def transcribe_audio(audio_path: str, api_key: str, folder_id: str,
                     language: str = "auto") -> str:
    """
    Transcribe audio using Yandex SpeechKit.
    Automatically splits large files into chunks.
    """
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    file_size = os.path.getsize(audio_path)
    file_size_mb = file_size / (1024 * 1024)
    print(f"\n[Transcription] File: {os.path.basename(audio_path)} ({file_size_mb:.1f} MB)")

    if language == "auto":
        language = "ru-RU"
        print(f"[Transcription] Language: auto-detect (trying {language})")
    else:
        print(f"[Transcription] Language: {language}")

    headers = {
        "Authorization": f"Api-Key {api_key}",
    }

    # If file is small enough, send directly
    if file_size < MAX_CHUNK_BYTES:
        print(f"[Transcription] Single chunk (file < 3.5 MB)")
        return _transcribe_chunk(audio_path, headers, folder_id, language)

    # Split into chunks and transcribe each
    duration = _get_duration(audio_path)
    num_chunks = math.ceil(duration / CHUNK_DURATION_SEC)
    print(f"[Transcription] Large file ({duration:.0f}s) → splitting into {num_chunks} chunks")

    chunks_dir = os.path.join(os.path.dirname(audio_path), "_chunks")
    os.makedirs(chunks_dir, exist_ok=True)

    transcripts = []
    operation_ids = []

    # Step 1: Split and submit all chunks
    for i in range(num_chunks):
        start = i * CHUNK_DURATION_SEC
        chunk_path = os.path.join(chunks_dir, f"chunk_{i:03d}.wav")

        # Extract chunk with FFmpeg
        cmd = [
            "ffmpeg", "-i", audio_path,
            "-ss", str(start),
            "-t", str(CHUNK_DURATION_SEC),
            "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1",
            "-y", chunk_path
        ]
        subprocess.run(cmd, capture_output=True, text=True)

        if not os.path.exists(chunk_path) or os.path.getsize(chunk_path) < 1000:
            continue

        # Submit chunk
        op_id = _submit_chunk(chunk_path, headers, folder_id, language)
        if op_id:
            operation_ids.append((i, op_id))
            print(f"[Transcription] Chunk {i+1}/{num_chunks} submitted")

        # Clean up chunk file
        os.unlink(chunk_path)

    # Step 2: Poll all operations
    print(f"[Transcription] Waiting for {len(operation_ids)} chunks...")
    for i, op_id in operation_ids:
        text = _poll_operation(op_id, headers)
        if text:
            transcripts.append(text)

    # Clean up
    try:
        os.rmdir(chunks_dir)
    except OSError:
        pass

    full_transcript = " ".join(transcripts)
    word_count = len(full_transcript.split())
    print(f"[Transcription] Done! {word_count} words from {len(operation_ids)} chunks")

    return full_transcript


def _submit_chunk(chunk_path: str, headers: dict,
                  folder_id: str, language: str) -> str:
    """Submit a single chunk for recognition, return operation ID."""
    with open(chunk_path, "rb") as f:
        audio_data = f.read()

    audio_base64 = base64.b64encode(audio_data).decode("utf-8")

    body = {
        "config": {
            "specification": {
                "languageCode": language,
                "model": "general",
                "audioEncoding": "LINEAR16_PCM",
                "sampleRateHertz": 16000,
                "audioChannelCount": 1,
                "rawResults": False,
            },
            "folderId": folder_id,
        },
        "audio": {
            "content": audio_base64,
        }
    }

    response = requests.post(YANDEX_STT_URL, headers=headers, json=body)

    if response.status_code != 200:
        print(f"[Transcription] Warning: chunk submit error ({response.status_code})")
        return None

    return response.json().get("id")


def _transcribe_chunk(audio_path: str, headers: dict,
                      folder_id: str, language: str) -> str:
    """Transcribe a single small audio file."""
    op_id = _submit_chunk(audio_path, headers, folder_id, language)
    if not op_id:
        raise RuntimeError("Failed to submit audio for transcription")

    print(f"[Transcription] Operation ID: {op_id}")
    return _poll_operation(op_id, headers)


def _poll_operation(operation_id: str, headers: dict,
                    max_wait: int = 600, poll_interval: int = 5) -> str:
    """Poll Yandex Cloud operation until it completes."""
    url = f"{YANDEX_OPERATIONS_URL}/{operation_id}"
    elapsed = 0

    while elapsed < max_wait:
        response = requests.get(url, headers=headers)
        if response.status_code != 200:
            print(f"[Transcription] Poll error ({response.status_code})")
            return ""

        result = response.json()

        if result.get("done"):
            if "error" in result:
                print(f"[Transcription] Chunk error: {result['error']}")
                return ""

            chunks = result.get("response", {}).get("chunks", [])
            texts = []
            for chunk in chunks:
                alternatives = chunk.get("alternatives", [])
                if alternatives:
                    texts.append(alternatives[0].get("text", ""))

            return " ".join(texts)

        elapsed += poll_interval
        mins = elapsed // 60
        secs = elapsed % 60
        print(f"[Transcription] Waiting... ({mins}m {secs:02d}s)", end="\r")
        time.sleep(poll_interval)

    print(f"[Transcription] Timeout for operation {operation_id}")
    return ""


def _get_duration(audio_path: str) -> float:
    """Get audio duration in seconds."""
    cmd = [
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        audio_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0


def transcribe_from_file(transcript_path: str) -> str:
    """Load transcript from a text file."""
    if not os.path.exists(transcript_path):
        raise FileNotFoundError(f"Transcript file not found: {transcript_path}")

    with open(transcript_path, "r", encoding="utf-8") as f:
        text = f.read().strip()

    word_count = len(text.split())
    print(f"[Transcription] Loaded from file: {word_count} words")
    return text


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv

    load_dotenv()

    if len(sys.argv) < 2:
        print("Usage: python transcriber.py <audio_file> [language]")
        sys.exit(1)

    audio_file = sys.argv[1]
    lang = sys.argv[2] if len(sys.argv) > 2 else "auto"

    api_key = os.getenv("YANDEX_API_KEY")
    folder_id = os.getenv("YANDEX_FOLDER_ID")

    if not api_key or not folder_id:
        print("Error: Set YANDEX_API_KEY and YANDEX_FOLDER_ID in .env")
        sys.exit(1)

    transcript = transcribe_audio(audio_file, api_key, folder_id, lang)
    print(f"\n--- Transcript ---\n{transcript[:500]}...")

    output = os.path.splitext(audio_file)[0] + "_transcript.txt"
    with open(output, "w", encoding="utf-8") as f:
        f.write(transcript)
    print(f"\nSaved to: {output}")
