#!/usr/bin/env python3
"""
April Full Audit — autonomous script that processes ALL lessons for April.
Runs in background via nohup. Updates Excel after each lesson.

Usage: nohup python3 april_full_audit.py &
Monitor: tail -f output/april_audit/progress.log
Stop: touch STOP
"""

import json, os, sys, time, math, subprocess, traceback
from datetime import date, datetime
from dotenv import load_dotenv

load_dotenv()

# === CONFIG ===
OUTPUT_DIR = "output/april_audit"
EXCEL_PATH = os.path.join(OUTPUT_DIR, "audit_april.xlsx")
LOG_PATH = os.path.join(OUTPUT_DIR, "progress.log")
RESULTS_PATH = os.path.join(OUTPUT_DIR, "results.json")
STOP_FILE = "STOP"
MODEL = "gpt-4o-mini"
DATE_FROM = date(2026, 4, 1)
DATE_TO = date(2026, 4, 16)

os.makedirs(OUTPUT_DIR, exist_ok=True)

# === LOGGING ===
def log(msg):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")

# === IAM TOKEN ===
def get_iam_token():
    import jwt as pyjwt, requests
    from cryptography.hazmat.primitives import serialization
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

# === TRANSCRIPTION ===
def transcribe_whisper(audio_path):
    import mlx_whisper
    result = mlx_whisper.transcribe(os.path.abspath(audio_path), path_or_hf_repo='mlx-community/whisper-large-v3-turbo', language='ru')
    return result["text"].strip()

def transcribe_yandex_kz(audio_path, iam_token):
    import grpc
    from yandex.cloud.ai.stt.v3 import stt_pb2, stt_service_pb2_grpc
    from audio_pipeline import get_duration

    duration = get_duration(audio_path)
    CHUNK_SEC = 60
    num_segments = math.ceil(duration / CHUNK_SEC)

    metadata = [('authorization', f'Bearer {iam_token}'), ('x-folder-id', 'ao7q131gmc26hn0ie0kk')]
    channel = grpc.secure_channel('stt.api.ml.yandexcloud.kz:443', grpc.ssl_channel_credentials())
    stub = stt_service_pb2_grpc.RecognizerStub(channel)

    all_texts = []
    for seg in range(num_segments):
        start = seg * CHUNK_SEC
        seg_path = os.path.join(OUTPUT_DIR, f'_seg_{seg}.wav')
        subprocess.run(['ffmpeg', '-i', audio_path, '-ss', str(start), '-t', str(CHUNK_SEC),
            '-acodec', 'pcm_s16le', '-ar', '16000', '-ac', '1', '-y', seg_path], capture_output=True)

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
                            language_code=['kk-KK']))))
            for i in range(0, len(data), 4000):
                yield stt_pb2.StreamingRequest(chunk=stt_pb2.AudioChunk(data=data[i:i+4000]))

        seg_texts = []
        try:
            for resp in stub.RecognizeStreaming(gen(audio_data), metadata=metadata, timeout=120):
                if resp.HasField('final'):
                    for alt in resp.final.alternatives:
                        seg_texts.append(alt.text)
                elif resp.HasField('final_refinement'):
                    for alt in resp.final_refinement.normalized_text.alternatives:
                        seg_texts.append(alt.text)
        except Exception as e:
            log(f"    Yandex seg {seg} error: {e}")

        all_texts.append(' '.join(seg_texts))
    return ' '.join(all_texts)

# === AI ANALYSIS ===
def analyze_lesson_mini(transcript, api_key, subject=""):
    from lesson_agent import SYSTEM_PROMPT, _build_user_message
    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    user_message = _build_user_message(transcript, subject=subject)

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        max_tokens=4096,
    )

    raw_text = response.choices[0].message.content
    try:
        text = raw_text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1]
            text = text.rsplit("```", 1)[0]
        return json.loads(text)
    except json.JSONDecodeError:
        return {"raw_response": raw_text, "parse_error": True}

# === EXCEL UPDATE ===
def update_excel(results_list):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = Workbook()
    ws = wb.active
    ws.title = 'Аудит Апрель 2026'

    header_font = Font(bold=True, color='FFFFFF', size=10)
    header_fill = PatternFill(start_color='2F5496', end_color='2F5496', fill_type='solid')
    good_fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
    warn_fill = PatternFill(start_color='FFEB9C', end_color='FFEB9C', fill_type='solid')
    bad_fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
    err_fill = PatternFill(start_color='D9D9D9', end_color='D9D9D9', fill_type='solid')
    thin_border = Border(left=Side(style='thin'), right=Side(style='thin'),
                         top=Side(style='thin'), bottom=Side(style='thin'))

    headers = [
        '#', 'Преподаватель', 'Группа', 'Дата', 'Оценка %', 'Уровень', 'Баллы',
        'Б1 Начало', 'Б1 Детали',
        'Б2 ДЗ', 'Б2 Детали',
        'Б3 Материал', 'Б3 Детали',
        'Б4 Активность', 'Б4 Детали',
        'Б5 Индивид', 'Б5 Детали',
        'Б6 ДЗ текущее', 'Б6 Детали',
        'Б7 Завершение', 'Б7 Детали',
        'ToV', 'ToV Детали',
        'Штрафы', 'Штрафы Детали',
        'Сильные стороны', 'Рекомендации', 'Резюме', 'Ссылка', 'Статус',
    ]

    score_fill = PatternFill(start_color='D6E4F0', end_color='D6E4F0', fill_type='solid')
    detail_fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')

    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center', wrap_text=True)
        cell.border = thin_border

    for i, x in enumerate(results_list):
        row = i + 2
        pct = x.get('percentage', 0)
        err = x.get('error', '')
        status = 'ERROR' if err else ('OK' if pct > 0 else 'NO DATA')

        data = [
            i + 1, x.get('teacher', ''), x.get('group', ''), x.get('date', ''),
            round(pct, 1) if not err else 'ERR', x.get('level', status),
            f"{x.get('positive_points','?')}/54" if not err else '',
            x.get('block_1', ''), x.get('block_1_detail', ''),
            x.get('block_2', ''), x.get('block_2_detail', ''),
            x.get('block_3', ''), x.get('block_3_detail', ''),
            x.get('block_4', ''), x.get('block_4_detail', ''),
            x.get('block_5', ''), x.get('block_5_detail', ''),
            x.get('block_6', ''), x.get('block_6_detail', ''),
            x.get('block_7', ''), x.get('block_7_detail', ''),
            x.get('tone', ''), x.get('tone_detail', ''),
            f"-{x.get('penalties', 0)}", x.get('penalties_detail', ''),
            x.get('strengths', ''), x.get('improvements', ''),
            x.get('summary', ''), x.get('link', ''), status,
        ]

        for col, val in enumerate(data, 1):
            cell = ws.cell(row=row, column=col, value=val)
            cell.border = thin_border
            cell.alignment = Alignment(wrap_text=True, vertical='top')
            # Color: percentage
            if col == 5:
                if err:
                    cell.fill = err_fill
                elif pct >= 75:
                    cell.fill = good_fill
                elif pct >= 60:
                    cell.fill = warn_fill
                elif pct > 0:
                    cell.fill = bad_fill
                else:
                    cell.fill = err_fill
            # Color: detail columns light gray
            if col in (9, 11, 13, 15, 17, 19, 21, 23, 25):
                cell.fill = detail_fill

    widths = [4, 25, 25, 11, 8, 13, 7,
              6, 45, 6, 45, 6, 45, 6, 45, 6, 45, 6, 45, 6, 45,
              6, 35, 7, 40, 35, 35, 45, 35, 8]
    for col, w in enumerate(widths, 1):
        if col <= 26:
            letter = chr(64 + col)
        else:
            letter = chr(64 + (col - 1) // 26) + chr(65 + (col - 1) % 26)
        ws.column_dimensions[letter].width = w

    ws.freeze_panes = 'A2'
    last_col = chr(64 + len(headers)) if len(headers) <= 26 else 'A' + chr(65 + len(headers) - 27)
    ws.auto_filter.ref = f'A1:{last_col}{len(results_list)+1}'
    wb.save(EXCEL_PATH)


# === MAIN ===
def main():
    import duckdb
    from alfacrm_source import get_lessons_with_recordings
    from gdrive import download_as_audio
    from audio_pipeline import remove_silence, get_duration

    openai_key = os.getenv('OPENAI_API_KEY')
    iam_token = get_iam_token()
    token_time = time.time()

    log("="*60)
    log("  APRIL FULL AUDIT — START")
    log(f"  Model: {MODEL}")
    log(f"  Period: {DATE_FROM} to {DATE_TO}")
    log("="*60)

    # Get all lessons
    lessons = get_lessons_with_recordings(date_from=DATE_FROM, date_to=DATE_TO, limit=2000)
    log(f"Total lessons with recordings: {len(lessons)}")

    # Enrich with group names
    con = duckdb.connect('../warehouse/data/warehouse.db', read_only=True)
    for l in lessons:
        lid = l['lesson_id']
        row = con.execute(f"""
            SELECT g.name FROM lessons le
            LEFT JOIN groups g ON g.id = CONCAT(le.group_id, '_b', CAST(le.branch AS VARCHAR))
            WHERE le.id = '{lid}'
        """).fetchone()
        l['group_name'] = row[0] if row else ''
    con.close()

    # Load existing results
    results = []
    processed_ids = set()
    if os.path.exists(RESULTS_PATH):
        with open(RESULTS_PATH) as f:
            results = json.load(f)
        processed_ids = set(r.get('lesson_id', '') for r in results)
        log(f"Resuming: {len(results)} already processed")

    total = len(lessons)
    start_time = time.time()

    for idx, lesson in enumerate(lessons):
        # Check stop signal
        if os.path.exists(STOP_FILE):
            log("STOP signal received. Stopping.")
            break

        lid = lesson['lesson_id']
        if lid in processed_ids:
            continue

        teacher = lesson.get('teacher_name') or 'unknown'
        group = lesson.get('group_name') or ''
        link = lesson['recording_links'][0]
        lesson_date = str(lesson['date'])
        subject = lesson.get('subject_name') or ''
        is_kaz = 'каз' in group.lower()
        lang = 'kk' if is_kaz else 'ru'

        # Progress
        done = len(processed_ids)
        pct_done = done / total * 100
        elapsed = time.time() - start_time
        if done > 0:
            avg = elapsed / done
            eta_sec = avg * (total - done)
            eta_h = int(eta_sec // 3600)
            eta_m = int((eta_sec % 3600) // 60)
            eta_str = f"~{eta_h}h {eta_m}m left"
        else:
            eta_str = "calculating..."

        log(f"[{done+1}/{total}] {pct_done:.0f}% | {eta_str} | {teacher[:25]} | {lesson_date} | {lang}")

        # Refresh IAM token every 50 min
        if time.time() - token_time > 3000:
            try:
                iam_token = get_iam_token()
                token_time = time.time()
                log("  IAM token refreshed")
            except Exception as e:
                log(f"  IAM refresh failed: {e}")

        result = {
            'teacher': teacher, 'date': lesson_date, 'subject': subject,
            'group': group, 'lesson_id': lid, 'link': link,
        }

        try:
            # Download
            safe = "".join(c if c.isalnum() or c in " _-" else "" for c in teacher)[:20]
            lesson_dir = os.path.join(OUTPUT_DIR, "lessons", f"{lesson_date}_{safe}_{lid}")
            os.makedirs(lesson_dir, exist_ok=True)

            raw_audio = os.path.join(lesson_dir, 'raw.wav')
            download_as_audio(link, raw_audio)

            # Trim silence
            trimmed = os.path.join(lesson_dir, 'trimmed.wav')
            remove_silence(raw_audio, trimmed)
            if os.path.exists(raw_audio):
                os.remove(raw_audio)

            duration = get_duration(trimmed)
            result['duration_sec'] = int(duration)
            result['duration_min'] = f"{int(duration)//60}:{int(duration)%60:02d}"

            # Check for no sound (less than 30 sec after silence removal)
            if duration < 30:
                result['status'] = 'НЕТ ЗВУКА'
                result['status_detail'] = f'После обрезки тишины осталось {int(duration)} сек — запись без звука'
                result['word_count'] = 0
                log(f"  НЕТ ЗВУКА: {int(duration)} сек после обрезки")
                if os.path.exists(trimmed):
                    os.remove(trimmed)
                results.append(result)
                processed_ids.add(lid)
                with open(RESULTS_PATH, 'w', encoding='utf-8') as f:
                    json.dump(results, f, ensure_ascii=False, indent=2, default=str)
                try:
                    update_excel(results)
                except Exception:
                    pass
                continue

            # Transcribe
            if is_kaz:
                transcript = transcribe_yandex_kz(trimmed, iam_token)
                result['transcription_engine'] = 'yandex_kz'
            else:
                transcript = transcribe_whisper(trimmed)
                result['transcription_engine'] = 'whisper_local'

            result['word_count'] = len(transcript.split())

            # Save transcript
            with open(os.path.join(lesson_dir, 'transcript.txt'), 'w', encoding='utf-8') as f:
                f.write(transcript)

            # Cleanup audio
            if os.path.exists(trimmed):
                os.remove(trimmed)

            if result['word_count'] < 50:
                result['status'] = 'НЕТ ЗВУКА'
                result['status_detail'] = f'{result["word_count"]} слов — запись без звука/речи'
                log(f"  НЕТ ЗВУКА: {result['word_count']} слов")
            else:
                # AI Analysis
                analysis = analyze_lesson_mini(transcript, openai_key, subject=subject)

                if not analysis.get('parse_error'):
                    calc = analysis.get('calculation', {})
                    result['percentage'] = calc.get('percentage', 0)
                    result['level'] = analysis.get('level', '?')
                    result['positive_points'] = calc.get('positive_points', 0)
                    result['penalties'] = calc.get('total_penalties', 0)
                    block_names = {1:'Начало', 2:'Проверка ДЗ', 3:'Новый материал',
                                   4:'Активность', 5:'Индивид. работа', 6:'Дом.задание', 7:'Завершение'}
                    for i in range(1, 8):
                        for block in analysis.get('blocks', []):
                            if block.get('id') == i:
                                result[f'block_{i}'] = f"{block.get('block_score',0)}/{block.get('max_score',0)}"
                                # Build detail with quotes
                                details = []
                                for c in block.get('criteria', []):
                                    mark = '+' if c.get('found') or c.get('score', 0) > 0 else '-'
                                    line = f"[{mark}] {c.get('name','')}"
                                    if c.get('quote'):
                                        line += f" | \"{c['quote'][:100]}\""
                                    details.append(line)
                                result[f'block_{i}_detail'] = '\n'.join(details)
                    tov = analysis.get('tone_of_voice', {})
                    result['tone'] = f"{tov.get('tone_score',0)}/{tov.get('max_score',10)}"
                    tov_details = []
                    for c in tov.get('criteria', []):
                        mark = '+' if c.get('found') or c.get('score', 0) > 0 else '-'
                        tov_details.append(f"[{mark}] {c.get('name','')}")
                    result['tone_detail'] = '\n'.join(tov_details)
                    result['bonuses'] = analysis.get('bonuses', {}).get('total_bonus', 0)
                    penalties_detail = []
                    for v in analysis.get('penalties', {}).get('tone_violations', []):
                        penalties_detail.append(f"[{v.get('severity','')}] {v.get('description','')} | \"{v.get('quote','')[:80]}\"")
                    result['penalties_detail'] = '\n'.join(penalties_detail)
                    result['strengths'] = '; '.join(analysis.get('strengths', []))
                    result['improvements'] = '; '.join(analysis.get('improvements', []))
                    result['summary'] = analysis.get('summary', '')

                    # Save report
                    with open(os.path.join(lesson_dir, 'report.json'), 'w', encoding='utf-8') as f:
                        json.dump(analysis, f, ensure_ascii=False, indent=2)

                    log(f"  Done: {result['percentage']:.1f}% | {result['word_count']} words")
                else:
                    result['percentage'] = 0
                    result['error'] = 'GPT parse error'
                    log(f"  GPT parse error")

        except Exception as e:
            result['error'] = str(e)[:200]
            log(f"  ERROR: {e}")
            # Cleanup any leftover files
            try:
                if os.path.exists(raw_audio):
                    os.remove(raw_audio)
            except:
                pass

        results.append(result)
        processed_ids.add(lid)

        # Save results JSON
        with open(RESULTS_PATH, 'w', encoding='utf-8') as f:
            json.dump(results, f, ensure_ascii=False, indent=2, default=str)

        # Update Excel
        try:
            update_excel(results)
        except Exception as e:
            log(f"  Excel update error: {e}")

    # Final summary
    ok = [r for r in results if not r.get('error') and r.get('percentage', 0) > 0]
    errors = [r for r in results if r.get('error')]
    log("="*60)
    log(f"  COMPLETE: {len(results)}/{total} processed")
    log(f"  OK: {len(ok)} | Errors: {len(errors)}")
    if ok:
        pcts = [r['percentage'] for r in ok]
        log(f"  Avg: {sum(pcts)/len(pcts):.1f}% | Best: {max(pcts):.1f}% | Worst: {min(pcts):.1f}%")
    log("="*60)


if __name__ == '__main__':
    main()
