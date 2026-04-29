#!/usr/bin/env python3
"""
Batch audit: 1 random lesson per teacher from last week.
Downloads → trims silence → transcribe → GPT-4o analysis.

Transcription strategy:
- Russian: mlx-whisper locally (FREE)
- Kazakh: Yandex SpeechKit KZ streaming (grant)
"""

import grpc, json, os, subprocess, math, time, random, sys, csv
from datetime import date, timedelta
from dotenv import load_dotenv
import jwt as pyjwt, requests
from cryptography.hazmat.primitives import serialization

from alfacrm_source import get_lessons_with_recordings
from gdrive import download_as_audio
from audio_pipeline import remove_silence, get_duration
from lesson_agent import analyze_lesson, format_report

load_dotenv()

# === CONFIG ===
OUTPUT_DIR = "output/batch_20teachers"
CHUNK_SEC = 60
AUDIO_CHUNK_BYTES = 4000
# Default language: "ru" for local Whisper, "kk" for Yandex KZ
DEFAULT_LANG = "ru"

os.makedirs(OUTPUT_DIR, exist_ok=True)


def get_iam_token():
    with open('credentials/authorized_key.json') as f:
        key = json.load(f)
    pk = key['private_key']
    pk = pk[pk.find('-----BEGIN PRIVATE KEY-----'):]
    priv = serialization.load_pem_private_key(pk.encode(), password=None)
    now = int(time.time())
    encoded = pyjwt.encode(
        {'aud': 'https://iam.api.yandexcloud.kz/iam/v1/tokens',
         'iss': key['service_account_id'], 'iat': now, 'exp': now + 3600},
        priv, algorithm='PS256', headers={'kid': key['id']})
    resp = requests.post('https://iam.api.yandexcloud.kz/iam/v1/tokens', json={'jwt': encoded})
    return resp.json()['iamToken']


def transcribe_local_whisper(audio_path, language="ru"):
    """Transcribe locally via mlx-whisper (FREE, fast on Apple Silicon)."""
    import mlx_whisper
    abs_path = os.path.abspath(audio_path)
    result = mlx_whisper.transcribe(abs_path, language=language)
    return result["text"].strip()


def transcribe_yandex_kz(audio_path, iam_token, language_code='kk-KK'):
    """Transcribe via Yandex SpeechKit KZ streaming API (for Kazakh)."""
    from yandex.cloud.ai.stt.v3 import stt_pb2, stt_service_pb2_grpc
    duration = get_duration(audio_path)
    num_segments = math.ceil(duration / CHUNK_SEC)

    metadata = [
        ('authorization', f'Bearer {iam_token}'),
        ('x-folder-id', 'ao7q131gmc26hn0ie0kk'),
    ]
    channel = grpc.secure_channel('stt.api.ml.yandexcloud.kz:443',
        grpc.ssl_channel_credentials())
    stub = stt_service_pb2_grpc.RecognizerStub(channel)

    all_texts = []
    for seg in range(num_segments):
        start = seg * CHUNK_SEC
        seg_path = os.path.join(OUTPUT_DIR, f'_seg_{seg}.wav')
        subprocess.run(['ffmpeg', '-i', audio_path, '-ss', str(start), '-t', str(CHUNK_SEC),
            '-acodec', 'pcm_s16le', '-ar', '16000', '-ac', '1', '-y', seg_path],
            capture_output=True)

        with open(seg_path, 'rb') as f:
            audio_data = f.read()
        os.unlink(seg_path)

        def gen(data):
            yield stt_pb2.StreamingRequest(
                session_options=stt_pb2.StreamingOptions(
                    recognition_model=stt_pb2.RecognitionModelOptions(
                        model='general',
                        audio_format=stt_pb2.AudioFormatOptions(
                            raw_audio=stt_pb2.RawAudio(
                                audio_encoding=stt_pb2.RawAudio.LINEAR16_PCM,
                                sample_rate_hertz=16000, audio_channel_count=1)),
                        language_restriction=stt_pb2.LanguageRestrictionOptions(
                            language_code=[language_code]))))
            for i in range(0, len(data), AUDIO_CHUNK_BYTES):
                yield stt_pb2.StreamingRequest(
                    chunk=stt_pb2.AudioChunk(data=data[i:i+AUDIO_CHUNK_BYTES]))

        seg_texts = []
        try:
            for resp in stub.RecognizeStreaming(gen(audio_data), metadata=metadata, timeout=120):
                if resp.HasField('final'):
                    for alt in resp.final.alternatives:
                        seg_texts.append(alt.text)
                elif resp.HasField('final_refinement'):
                    for alt in resp.final_refinement.normalized_text.alternatives:
                        seg_texts.append(alt.text)
        except grpc.RpcError as e:
            print(f'    Seg {seg+1} error: {e.code()}')

        all_texts.append(' '.join(seg_texts))

    return ' '.join(all_texts)


def process_lesson(lesson, iam_token, openai_key, lang="ru"):
    """Full pipeline for one lesson. lang='ru' → local Whisper, lang='kk' → Yandex KZ."""
    teacher = lesson.get('teacher_name') or 'unknown'
    link = lesson['recording_links'][0]
    lesson_date = str(lesson['date'])
    subject = lesson.get('subject_name') or ''
    group = lesson.get('group_name') or ''
    lesson_id = lesson['lesson_id']

    safe_name = "".join(c if c.isalnum() or c in " _-" else "" for c in teacher)[:25]
    base = f"{lesson_date}_{safe_name}"
    lesson_dir = os.path.join(OUTPUT_DIR, base)
    os.makedirs(lesson_dir, exist_ok=True)

    result = {
        'teacher': teacher,
        'date': lesson_date,
        'subject': subject,
        'group': group,
        'lesson_id': lesson_id,
        'link': link,
    }

    try:
        # Step 1: Download
        print(f'  [1/4] Downloading...')
        raw_audio = os.path.join(lesson_dir, 'raw.wav')
        download_as_audio(link, raw_audio)

        # Step 2: Trim silence
        print(f'  [2/4] Trimming silence...')
        trimmed = os.path.join(lesson_dir, 'trimmed.wav')
        remove_silence(raw_audio, trimmed)
        if os.path.exists(raw_audio):
            os.remove(raw_audio)

        duration = get_duration(trimmed)
        result['duration_sec'] = int(duration)
        result['duration_min'] = f"{int(duration)//60}:{int(duration)%60:02d}"

        # Step 3: Transcribe
        if lang == "kk":
            print(f'  [3/4] Transcribing via Yandex KZ ({duration/60:.1f} min)...')
            transcript = transcribe_yandex_kz(trimmed, iam_token, language_code='kk-KK')
            result['transcription_engine'] = 'yandex_kz'
        else:
            print(f'  [3/4] Transcribing via local Whisper ({duration/60:.1f} min)...')
            transcript = transcribe_local_whisper(trimmed, language='ru')
            result['transcription_engine'] = 'whisper_local'
        result['word_count'] = len(transcript.split())

        # Save transcript
        with open(os.path.join(lesson_dir, 'transcript.txt'), 'w', encoding='utf-8') as f:
            f.write(transcript)

        # Clean up audio
        if os.path.exists(trimmed):
            os.remove(trimmed)

        if len(transcript.strip()) < 50:
            result['error'] = 'Transcript too short'
            return result

        # Step 4: AI Analysis
        print(f'  [4/4] AI Analysis...')
        analysis = analyze_lesson(transcript=transcript, api_key=openai_key, subject=subject)
        report = format_report(analysis)

        with open(os.path.join(lesson_dir, 'report.json'), 'w', encoding='utf-8') as f:
            json.dump(analysis, f, ensure_ascii=False, indent=2)
        with open(os.path.join(lesson_dir, 'report.txt'), 'w', encoding='utf-8') as f:
            f.write(report)

        # Extract scores
        calc = analysis.get('calculation', {})
        result['percentage'] = calc.get('percentage', 0)
        result['level'] = analysis.get('level', '?')
        result['positive_points'] = calc.get('positive_points', 0)
        result['penalties'] = calc.get('total_penalties', 0)

        # Block scores
        for block in analysis.get('blocks', []):
            bid = block.get('id', 0)
            result[f'block_{bid}'] = f"{block.get('block_score', 0)}/{block.get('max_score', 0)}"

        # Tone of voice
        tov = analysis.get('tone_of_voice', {})
        result['tone'] = f"{tov.get('tone_score', 0)}/{tov.get('max_score', 10)}"

        # Bonuses
        bonuses = analysis.get('bonuses', {})
        result['bonus'] = bonuses.get('total_bonus', 0)

        # Strengths & improvements
        result['strengths'] = '; '.join(analysis.get('strengths', []))
        result['improvements'] = '; '.join(analysis.get('improvements', []))
        result['summary'] = analysis.get('summary', '')

    except Exception as e:
        result['error'] = str(e)[:200]
        print(f'  ERROR: {e}')

    return result


def main():
    # Get lessons
    lessons = get_lessons_with_recordings(
        date_from=date(2026, 4, 7), date_to=date(2026, 4, 16), limit=500)

    # One random lesson per teacher
    random.seed(42)
    by_teacher = {}
    for l in lessons:
        t = l.get('teacher_name') or 'unknown'
        if t not in by_teacher:
            by_teacher[t] = []
        by_teacher[t].append(l)

    selected = []
    for teacher in sorted(by_teacher.keys()):
        lesson = random.choice(by_teacher[teacher])
        if lesson.get('recording_links'):
            selected.append(lesson)

    print(f'Teachers: {len(selected)}')
    print(f'Starting batch audit...\n')

    # Get tokens
    iam_token = get_iam_token()
    openai_key = os.getenv('OPENAI_API_KEY')
    token_refresh_time = time.time()

    results = []
    batch_start = time.time()
    times_per_lesson = []

    for i, lesson in enumerate(selected):
        lesson_start = time.time()
        teacher = lesson.get('teacher_name') or 'unknown'
        group = lesson.get('group_name') or ''

        # Detect language from group name: "каз" in name → Kazakh → Yandex
        lang = "kk" if "каз" in group.lower() else "ru"
        engine = "Yandex KZ" if lang == "kk" else "Whisper local"

        # Progress
        pct = (i / len(selected)) * 100
        if times_per_lesson:
            avg_time = sum(times_per_lesson) / len(times_per_lesson)
            remaining = avg_time * (len(selected) - i)
            eta_min = int(remaining // 60)
            eta_sec = int(remaining % 60)
            eta_str = f"~{eta_min}m {eta_sec:02d}s left"
        else:
            eta_str = "calculating..."

        print(f'\n{"#"*60}')
        print(f'  [{i+1}/{len(selected)}] {pct:.0f}% done | {eta_str}')
        print(f'  Teacher: {teacher}')
        print(f'  Date: {lesson["date"]} | Group: {group}')
        print(f'  Language: {lang} → {engine}')
        print(f'{"#"*60}')

        # Refresh IAM token every 50 minutes
        if time.time() - token_refresh_time > 3000:
            print('  Refreshing IAM token...')
            iam_token = get_iam_token()
            token_refresh_time = time.time()

        result = process_lesson(lesson, iam_token, openai_key, lang=lang)
        results.append(result)

        lesson_elapsed = time.time() - lesson_start
        times_per_lesson.append(lesson_elapsed)

        # Save intermediate results
        with open(os.path.join(OUTPUT_DIR, 'results.json'), 'w', encoding='utf-8') as f:
            json.dump(results, f, ensure_ascii=False, indent=2, default=str)

        print(f'  Result: {result.get("percentage", "ERR")}% - {result.get("level", "?")} ({lesson_elapsed:.0f}s)')

    # Save CSV
    csv_path = os.path.join(OUTPUT_DIR, 'results.csv')
    if results:
        keys = results[0].keys()
        with open(csv_path, 'w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=keys)
            writer.writeheader()
            writer.writerows(results)

    # Print summary
    print(f'\n\n{"="*70}')
    print(f'  BATCH AUDIT COMPLETE: {len(results)} teachers')
    print(f'{"="*70}')

    successful = [r for r in results if 'error' not in r]
    failed = [r for r in results if 'error' in r]

    if successful:
        pcts = [r['percentage'] for r in successful]
        avg = sum(pcts) / len(pcts)
        print(f'  Average quality: {avg:.1f}%')
        print()
        for r in sorted(successful, key=lambda x: x['percentage'], reverse=True):
            print(f"  {r['percentage']:5.1f}% | {r['teacher'][:30]:<30} | {r['level']}")

    if failed:
        print(f'\n  Failed ({len(failed)}):')
        for r in failed:
            print(f"    {r['teacher']}: {r.get('error', '?')[:80]}")

    print(f'\n  Results: {OUTPUT_DIR}/results.json')
    print(f'  CSV: {csv_path}')


if __name__ == '__main__':
    main()
