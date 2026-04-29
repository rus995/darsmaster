"""
Audio Pipeline: Video → Audio → Silence Removal

Replaces the manual steps:
1. CloudConvert / FreeConvert (video → audio)
2. onlineconverter.com/remove-silence (silence trimming)

Now it's all done locally with FFmpeg.
"""

import subprocess
import os
import sys


def extract_audio(video_path: str, output_path: str = None) -> str:
    """Extract audio from video file (replaces CloudConvert/FreeConvert)."""
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    if output_path is None:
        base = os.path.splitext(video_path)[0]
        output_path = f"{base}_raw.wav"

    print(f"[1/2] Extracting audio from video...")
    cmd = [
        "ffmpeg", "-i", video_path,
        "-vn",                  # no video
        "-acodec", "pcm_s16le", # WAV format
        "-ar", "16000",         # 16kHz — optimal for speech recognition
        "-ac", "1",             # mono
        "-y",                   # overwrite
        output_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg error: {result.stderr}")

    original_size = os.path.getsize(video_path) / (1024 * 1024)
    audio_size = os.path.getsize(output_path) / (1024 * 1024)
    print(f"    Video: {original_size:.1f} MB → Audio: {audio_size:.1f} MB")

    return output_path


def remove_silence(audio_path: str, output_path: str = None,
                   silence_threshold: str = "-35dB",
                   min_silence_duration: float = 0.5) -> str:
    """
    Remove silence from audio (replaces onlineconverter.com/remove-silence).

    This is the key cost optimization — Yandex SpeechKit charges per audio duration,
    so trimming silence directly reduces COGS.

    Args:
        audio_path: path to input audio
        silence_threshold: volume below which is considered silence (default -35dB)
        min_silence_duration: minimum silence duration in seconds to remove (default 0.5s)
    """
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    if output_path is None:
        base = os.path.splitext(audio_path)[0]
        # Remove _raw suffix if present
        if base.endswith("_raw"):
            base = base[:-4]
        output_path = f"{base}_trimmed.wav"

    print(f"[2/2] Removing silence (threshold={silence_threshold})...")

    # FFmpeg silenceremove filter:
    # - First pass: remove leading silence
    # - Second pass: remove silence throughout the audio
    silence_filter = (
        f"silenceremove="
        f"stop_periods=-1:"
        f"stop_duration={min_silence_duration}:"
        f"stop_threshold={silence_threshold}"
    )

    cmd = [
        "ffmpeg", "-i", audio_path,
        "-af", silence_filter,
        "-ar", "16000",
        "-ac", "1",
        "-y",
        output_path
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg silence removal error: {result.stderr}")

    original_duration = get_duration(audio_path)
    trimmed_duration = get_duration(output_path)
    saved_pct = (1 - trimmed_duration / original_duration) * 100 if original_duration > 0 else 0

    print(f"    Before: {format_duration(original_duration)}")
    print(f"    After:  {format_duration(trimmed_duration)}")
    print(f"    Saved:  {saved_pct:.0f}% of audio duration (= {saved_pct:.0f}% cost reduction on transcription)")

    return output_path


def get_duration(audio_path: str) -> float:
    """Get audio duration in seconds using ffprobe."""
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


def format_duration(seconds: float) -> str:
    """Format seconds as MM:SS."""
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def process_video(video_path: str, output_dir: str = None,
                  silence_threshold: str = "-35dB") -> str:
    """
    Full pipeline: Video → Audio → Silence Removal.
    Returns path to trimmed audio file ready for transcription.
    """
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        base_name = os.path.splitext(os.path.basename(video_path))[0]
        raw_audio = os.path.join(output_dir, f"{base_name}_raw.wav")
        trimmed_audio = os.path.join(output_dir, f"{base_name}_trimmed.wav")
    else:
        raw_audio = None
        trimmed_audio = None

    # Step 1: Extract audio
    raw_path = extract_audio(video_path, raw_audio)

    # Step 2: Remove silence
    trimmed_path = remove_silence(raw_path, trimmed_audio, silence_threshold)

    # Clean up raw audio to save disk space
    if os.path.exists(raw_path) and raw_path != trimmed_path:
        os.remove(raw_path)
        print(f"    Cleaned up intermediate file: {os.path.basename(raw_path)}")

    print(f"\n    Ready for transcription: {trimmed_path}")
    return trimmed_path


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python audio_pipeline.py <video_file>")
        print("Example: python audio_pipeline.py lesson_2024_03_15.mp4")
        sys.exit(1)

    video_file = sys.argv[1]
    result = process_video(video_file, output_dir="output")
    print(f"\nDone! Trimmed audio: {result}")
