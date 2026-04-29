#!/usr/bin/env python3
"""
DarsMaster — Lesson Quality Audit Assistant

One command replaces your entire manual workflow:

BEFORE (manual):
  1. AlfaCRM → copy Google Drive link
  2. Open Google Drive → CloudConvert/FreeConvert → convert video to audio
  3. onlineconverter.com → remove silence from audio
  4. Yandex SpeechKit → upload audio → wait → copy transcript
  5. OpenAI GPT → paste transcript → wait for analysis

AFTER (DarsMaster):
  python darsmaster.py "https://drive.google.com/file/d/.../view"

Usage:
  python darsmaster.py <google_drive_url_or_local_file> [options]
  python darsmaster.py --transcript existing_transcript.txt [options]
"""

import argparse
import json
import os
import sys
from datetime import datetime
from dotenv import load_dotenv

from audio_pipeline import remove_silence
from transcriber import transcribe_audio, transcribe_from_file
from lesson_agent import analyze_lesson, format_report


def is_gdrive_url(s: str) -> bool:
    return s.startswith("http") and "drive.google.com" in s


def main():
    parser = argparse.ArgumentParser(
        description="DarsMaster — AI Lesson Quality Audit",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Google Drive link
  python darsmaster.py "https://drive.google.com/file/d/abc123/view"

  # With subject and grade
  python darsmaster.py "https://drive.google.com/file/d/abc123/view" --subject "Scratch" --grade "5 класс"

  # Local file
  python darsmaster.py lesson.mp4

  # Existing transcript
  python darsmaster.py --transcript transcript.txt --subject "Python"
        """
    )
    parser.add_argument("input", nargs="?", help="Google Drive URL or local video/audio file")
    parser.add_argument("--subject", help="Subject name")
    parser.add_argument("--grade", help="Grade level")
    parser.add_argument("--plan", help="Path to lesson plan file")
    parser.add_argument("--context", help="Path to regulations/context file")
    parser.add_argument("--language", default="auto", help="Language: ru-RU, kk-KK, auto")
    parser.add_argument("--transcript", help="Use existing transcript file")
    parser.add_argument("--output-dir", default="output", help="Output directory")
    parser.add_argument("--silence-threshold", default="-35dB", help="Silence threshold")

    args = parser.parse_args()

    if not args.input and not args.transcript:
        parser.print_help()
        sys.exit(1)

    load_dotenv()
    yandex_key = os.getenv("YANDEX_API_KEY")
    yandex_folder = os.getenv("YANDEX_FOLDER_ID")
    openai_key = os.getenv("OPENAI_API_KEY")
    credentials_path = os.getenv("GOOGLE_CREDENTIALS_PATH")

    os.makedirs(args.output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    print("=" * 60)
    print("  DarsMaster — AI Lesson Quality Audit")
    print("=" * 60)

    # ─── STEP 1: Get transcript ───────────────────────────────
    transcript = None
    transcript_path = None

    if args.transcript:
        print(f"\n--- Step 1: Loading transcript ---")
        transcript = transcribe_from_file(args.transcript)
        base_name = os.path.splitext(os.path.basename(args.transcript))[0]

    elif is_gdrive_url(args.input):
        from gdrive import download_as_audio, extract_file_id
        file_id = extract_file_id(args.input)
        base_name = f"lesson_{file_id[:8]}"

        # Google Drive API → FFmpeg extracts audio (video NOT saved)
        print(f"\n--- Step 1a: Downloading audio from Google Drive ---")
        audio_path = os.path.join(args.output_dir, f"{base_name}_raw.wav")
        download_as_audio(args.input, audio_path, credentials_path=credentials_path)

        # Remove silence
        print(f"\n--- Step 1b: Removing silence ---")
        trimmed_audio = remove_silence(
            audio_path,
            output_path=os.path.join(args.output_dir, f"{base_name}_trimmed.wav"),
            silence_threshold=args.silence_threshold,
        )
        if os.path.exists(audio_path) and audio_path != trimmed_audio:
            os.remove(audio_path)

        # Transcribe
        print(f"\n--- Step 1c: Transcribing ---")
        if not yandex_key or not yandex_folder:
            print("Error: YANDEX_API_KEY and YANDEX_FOLDER_ID required in .env")
            sys.exit(1)
        transcript = transcribe_audio(trimmed_audio, yandex_key, yandex_folder, args.language)

        transcript_path = os.path.join(args.output_dir, f"{base_name}_transcript.txt")
        with open(transcript_path, "w", encoding="utf-8") as f:
            f.write(transcript)

    else:
        # Local file
        input_file = args.input
        base_name = os.path.splitext(os.path.basename(input_file))[0]
        audio_exts = {".wav", ".mp3", ".ogg", ".flac", ".m4a"}
        video_exts = {".mp4", ".webm", ".mkv", ".avi", ".mov"}
        ext = os.path.splitext(input_file)[1].lower()

        if ext in video_exts:
            print(f"\n--- Step 1a: Extracting audio from video ---")
            from audio_pipeline import process_video
            trimmed_audio = process_video(input_file, args.output_dir, args.silence_threshold)
        elif ext in audio_exts:
            print(f"\n--- Step 1a: Removing silence ---")
            trimmed_audio = remove_silence(input_file,
                output_path=os.path.join(args.output_dir, f"{base_name}_trimmed.wav"),
                silence_threshold=args.silence_threshold)
        else:
            print(f"Error: Unsupported format '{ext}'")
            sys.exit(1)

        print(f"\n--- Step 1b: Transcribing ---")
        if not yandex_key or not yandex_folder:
            print("Error: YANDEX_API_KEY and YANDEX_FOLDER_ID required in .env")
            sys.exit(1)
        transcript = transcribe_audio(trimmed_audio, yandex_key, yandex_folder, args.language)
        transcript_path = os.path.join(args.output_dir, f"{base_name}_transcript.txt")
        with open(transcript_path, "w", encoding="utf-8") as f:
            f.write(transcript)

    if not transcript or len(transcript.strip()) < 50:
        print("Error: Transcript too short or empty.")
        sys.exit(1)

    # ─── STEP 2: Load context ────────────────────────────────
    lesson_plan = None
    additional_context = None
    if args.plan:
        with open(args.plan, "r", encoding="utf-8") as f:
            lesson_plan = f.read()
    if args.context:
        with open(args.context, "r", encoding="utf-8") as f:
            additional_context = f.read()

    # ─── STEP 3: AI Analysis ─────────────────────────────────
    print(f"\n--- Step 2: AI Analysis (OpenAI) ---")
    if not openai_key:
        print("Error: OPENAI_API_KEY required in .env")
        sys.exit(1)

    analysis = analyze_lesson(
        transcript=transcript, api_key=openai_key,
        lesson_plan=lesson_plan, subject=args.subject,
        grade_level=args.grade, additional_context=additional_context,
    )

    # ─── STEP 4: Output ──────────────────────────────────────
    report = format_report(analysis)
    print(report)

    json_path = os.path.join(args.output_dir, f"{base_name}_report_{timestamp}.json")
    txt_path = os.path.join(args.output_dir, f"{base_name}_report_{timestamp}.txt")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=2)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(report)

    print(f"\nFiles saved:")
    print(f"  JSON: {json_path}")
    print(f"  Text: {txt_path}")
    if transcript_path:
        print(f"  Transcript: {transcript_path}")

    score = analysis.get("overall_score", "?")
    red_flags = len(analysis.get("red_flags", []))
    print(f"\n{'='*60}")
    print(f"  Overall score: {score}/10", end="")
    if red_flags:
        print(f"  |  RED FLAGS: {red_flags}")
    else:
        print(f"  |  No critical issues")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
