#!/usr/bin/env python3
"""
Batch Audit — pull lessons from AlfaCRM warehouse and audit them automatically.

Pipeline (all free except OpenAI):
  AlfaCRM (DuckDB) → Google Drive links
  → Google Drive API (free) → FFmpeg extracts audio (video not saved)
  → FFmpeg removes silence
  → Yandex SpeechKit (free trial) → transcript
  → OpenAI GPT-4o → audit report

Usage:
  python batch_audit.py --from 2026-04-15 --to 2026-04-15
  python batch_audit.py --from 2026-04-14 --teacher "Муратов"
  python batch_audit.py --days 3 --limit 10
  python batch_audit.py --from 2026-04-15 --dry-run
"""

import argparse
import json
import os
import sys
from datetime import date, timedelta
from dotenv import load_dotenv

from alfacrm_source import get_lessons_with_recordings, print_lessons_summary
from gdrive import download_as_audio
from audio_pipeline import remove_silence
from transcriber import transcribe_audio
from lesson_agent import analyze_lesson, format_report


def load_audited_log(log_path: str) -> dict:
    """Load log of already-audited lessons."""
    if os.path.exists(log_path):
        with open(log_path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_audited_log(log_path: str, log: dict):
    """Save updated audit log."""
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump(log, f, ensure_ascii=False, indent=2, default=str)


def audit_lesson(lesson: dict, link: str, output_dir: str,
                 yandex_key: str, yandex_folder: str,
                 openai_key: str, credentials_path: str = None,
                 language: str = "auto") -> dict:
    """Run full audit pipeline on a single lesson."""

    lesson_id = lesson["lesson_id"]
    teacher = lesson.get("teacher_name") or "unknown"
    subject = lesson.get("subject_name") or ""
    date_str = str(lesson["date"])

    safe_teacher = "".join(c if c.isalnum() or c in " _-" else "" for c in teacher)[:30]
    base_name = f"{date_str}_{safe_teacher}_{lesson_id}"
    lesson_dir = os.path.join(output_dir, base_name)
    os.makedirs(lesson_dir, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"  Lesson: {lesson_id}")
    print(f"  Date: {date_str}")
    print(f"  Teacher: {teacher}")
    print(f"  Subject: {subject}")
    print(f"{'='*60}")

    # Step 1: Download audio from Google Drive (video NOT saved to disk)
    print(f"\n[1/4] Downloading audio from Google Drive...")
    audio_path = os.path.join(lesson_dir, f"{base_name}_raw.wav")
    download_as_audio(link, audio_path, credentials_path=credentials_path)

    # Step 2: Remove silence
    print(f"\n[2/4] Removing silence...")
    trimmed_path = remove_silence(
        audio_path,
        output_path=os.path.join(lesson_dir, f"{base_name}_trimmed.wav"),
    )
    if os.path.exists(audio_path) and audio_path != trimmed_path:
        os.remove(audio_path)

    # Step 3: Transcribe
    print(f"\n[3/4] Transcribing (Yandex SpeechKit)...")
    transcript = transcribe_audio(trimmed_path, yandex_key, yandex_folder, language)

    transcript_path = os.path.join(lesson_dir, "transcript.txt")
    with open(transcript_path, "w", encoding="utf-8") as f:
        f.write(transcript)

    # Step 4: AI Analysis
    print(f"\n[4/4] AI Analysis (OpenAI)...")
    analysis = analyze_lesson(
        transcript=transcript,
        api_key=openai_key,
        subject=subject,
    )

    # Save results
    report = format_report(analysis)
    print(report)

    with open(os.path.join(lesson_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=2)

    with open(os.path.join(lesson_dir, "report.txt"), "w", encoding="utf-8") as f:
        f.write(report)

    calc = analysis.get("calculation", {})
    penalties = analysis.get("penalties", {})
    meta = {
        "lesson_id": lesson_id,
        "date": date_str,
        "teacher": teacher,
        "subject": subject,
        "group": lesson.get("group_name"),
        "recording_link": link,
        "percentage": calc.get("percentage", 0),
        "level": analysis.get("level", "?"),
        "positive_points": calc.get("positive_points", 0),
        "penalties": calc.get("total_penalties", 0),
        "tone_violations": [v.get("description", "") for v in penalties.get("tone_violations", [])],
        "requires_manual_review": analysis.get("requires_manual_review", False),
    }
    with open(os.path.join(lesson_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2, default=str)

    # Clean up audio
    if os.path.exists(trimmed_path):
        os.remove(trimmed_path)

    return meta


def main():
    parser = argparse.ArgumentParser(
        description="DarsMaster Batch Audit — audit lessons from AlfaCRM automatically"
    )
    parser.add_argument("--from", dest="date_from", help="Start date (YYYY-MM-DD)")
    parser.add_argument("--to", dest="date_to", help="End date (YYYY-MM-DD)")
    parser.add_argument("--days", type=int, help="Audit last N days")
    parser.add_argument("--teacher", help="Filter by teacher name")
    parser.add_argument("--subject", help="Filter by subject name")
    parser.add_argument("--limit", type=int, default=10, help="Max lessons to audit (default: 10)")
    parser.add_argument("--language", default="auto", help="Language: ru-RU, kk-KK, auto")
    parser.add_argument("--output-dir", default="output/batch", help="Output directory")
    parser.add_argument("--dry-run", action="store_true", help="Show lessons but don't audit")
    parser.add_argument("--skip-audited", action="store_true", help="Skip already audited lessons")

    args = parser.parse_args()

    load_dotenv()
    yandex_key = os.getenv("YANDEX_API_KEY")
    yandex_folder = os.getenv("YANDEX_FOLDER_ID")
    openai_key = os.getenv("OPENAI_API_KEY")
    credentials_path = os.getenv("GOOGLE_CREDENTIALS_PATH")

    # Date range
    if args.days:
        d_from = date.today() - timedelta(days=args.days)
        d_to = date.today()
    else:
        d_from = date.fromisoformat(args.date_from) if args.date_from else date.today() - timedelta(days=1)
        d_to = date.fromisoformat(args.date_to) if args.date_to else date.today()

    print("=" * 60)
    print("  DarsMaster — Batch Audit")
    print(f"  Period: {d_from} -> {d_to}")
    if args.teacher:
        print(f"  Teacher: {args.teacher}")
    print("=" * 60)

    # Pull lessons from warehouse
    lessons = get_lessons_with_recordings(
        date_from=d_from,
        date_to=d_to,
        teacher_name=args.teacher,
        subject=args.subject,
        limit=args.limit,
    )

    # Skip already audited
    audit_log_path = os.path.join(args.output_dir, "audit_log.json")
    audit_log = load_audited_log(audit_log_path) if args.skip_audited else {}

    if args.skip_audited:
        before = len(lessons)
        lessons = [l for l in lessons if l["lesson_id"] not in audit_log]
        skipped = before - len(lessons)
        if skipped:
            print(f"\nSkipped {skipped} already audited lessons")

    print_lessons_summary(lessons)

    if args.dry_run:
        print("\n[DRY RUN] No audits performed.")
        return

    if not lessons:
        print("\nNo lessons to audit.")
        return

    # Validate API keys
    missing = []
    if not yandex_key:
        missing.append("YANDEX_API_KEY")
    if not yandex_folder:
        missing.append("YANDEX_FOLDER_ID")
    if not openai_key:
        missing.append("OPENAI_API_KEY")
    if missing:
        print(f"\nError: Missing in .env: {', '.join(missing)}")
        sys.exit(1)

    # Process each lesson
    os.makedirs(args.output_dir, exist_ok=True)
    results = []

    for i, lesson in enumerate(lessons):
        links = lesson.get("recording_links", [])
        if not links:
            continue

        link = links[0]
        print(f"\n\n{'#'*60}")
        print(f"  LESSON {i+1}/{len(lessons)}")
        print(f"{'#'*60}")

        try:
            meta = audit_lesson(
                lesson, link, args.output_dir,
                yandex_key, yandex_folder, openai_key,
                credentials_path, args.language,
            )
            results.append(meta)

            audit_log[lesson["lesson_id"]] = meta
            save_audited_log(audit_log_path, audit_log)

        except Exception as e:
            print(f"\n  ERROR: {e}")
            results.append({
                "lesson_id": lesson["lesson_id"],
                "error": str(e),
            })
            continue

    # Final summary
    print(f"\n\n{'='*60}")
    print(f"  BATCH AUDIT COMPLETE")
    print(f"{'='*60}")
    print(f"  Processed: {len(results)}/{len(lessons)} lessons")

    successful = [r for r in results if "error" not in r]
    failed = [r for r in results if "error" in r]

    if successful:
        pcts = [r["percentage"] for r in successful if r.get("percentage")]
        avg_pct = sum(pcts) / len(pcts) if pcts else 0
        total_penalties = sum(r.get("penalties", 0) for r in successful)
        manual_review = sum(1 for r in successful if r.get("requires_manual_review"))
        print(f"  Average quality: {avg_pct:.1f}%")
        print(f"  Total penalties: {total_penalties}")
        if manual_review:
            print(f"  Requires manual review: {manual_review}")

        print(f"\n  Results by teacher:")
        for r in successful:
            pct = r.get("percentage", 0)
            level = r.get("level", "?")
            penalty_str = f" [штраф: -{r['penalties']}]" if r.get("penalties") else ""
            print(f"    {r['date']} | {r['teacher']}: {pct:.1f}% ({level}){penalty_str}")

    if failed:
        print(f"\n  Failed ({len(failed)}):")
        for r in failed:
            print(f"    {r['lesson_id']}: {r['error']}")

    print(f"\n  Reports saved to: {args.output_dir}")


if __name__ == "__main__":
    main()
