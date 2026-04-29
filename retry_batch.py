#!/usr/bin/env python3
"""Retry failed lessons with alternative recordings."""

import json, os, time, sys
from dotenv import load_dotenv
from batch_run import process_lesson, get_iam_token, transcribe_local_whisper, transcribe_yandex_kz
from gdrive import download_as_audio
from audio_pipeline import remove_silence, get_duration
from lesson_agent import analyze_lesson, format_report

load_dotenv()

OUTPUT_DIR = "output/batch_20teachers"
MAX_ATTEMPTS = 3  # try up to 3 different recordings per teacher

with open(f'{OUTPUT_DIR}/retry_plan.json') as f:
    retry_plan = json.load(f)

with open(f'{OUTPUT_DIR}/results.json') as f:
    results = json.load(f)

iam_token = get_iam_token()
openai_key = os.getenv('OPENAI_API_KEY')
token_time = time.time()

total = len(retry_plan)
completed = 0

for rt in retry_plan:
    teacher = rt['teacher']
    lang = rt['lang']
    engine = "Yandex KZ" if lang == "kk" else "Whisper local"

    completed += 1
    pct_done = completed / total * 100
    print(f'\n{"#"*70}')
    print(f'  RETRY [{completed}/{total}] {pct_done:.0f}% | {teacher}')
    print(f'  Language: {lang} → {engine}')
    print(f'{"#"*70}')

    # Refresh IAM token if needed
    if time.time() - token_time > 3000:
        iam_token = get_iam_token()
        token_time = time.time()

    retry_lesson = rt.get('retry_lesson')
    if not retry_lesson:
        print(f'  No alternative recordings available!')
        continue

    result = process_lesson(retry_lesson, iam_token, openai_key, lang=lang)

    pct = result.get('percentage', 0)
    err = result.get('error', '')
    words = result.get('word_count', 0)

    if err or (pct == 0 and words < 200):
        print(f'  Still failed: {err or "no speech"}. Will need manual check.')

    # Update results - find and replace the original entry
    for i, r in enumerate(results):
        if r['teacher'] == teacher:
            result['_retry'] = True
            result['_retry_reason'] = rt['reason']
            results[i] = result
            break

    # Save intermediate
    with open(f'{OUTPUT_DIR}/results.json', 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)

    print(f'  Result: {pct:.1f}% - {result.get("level", "?")} | {words} words')

print(f'\n{"="*70}')
print(f'  RETRY COMPLETE')
print(f'{"="*70}')

ok = [r for r in results if not r.get('error') and r.get('percentage', 0) > 0]
still_retry = [r for r in results if not r.get('error') and (r.get('percentage', 0) == 0)]
errors = [r for r in results if r.get('error')]

print(f'  Success: {len(ok)}/20')
print(f'  Still 0%: {len(still_retry)}')
print(f'  Errors: {len(errors)}')

if ok:
    pcts = [r['percentage'] for r in ok]
    print(f'  Avg score: {sum(pcts)/len(pcts):.1f}%')
