#!/usr/bin/env python3
"""
Generate per-teacher reports with extended recommendations.
- Aggregates all lessons per teacher
- Computes statistics per block (averages, trends, recurring issues)
- Uses GPT to generate personalized recommendations based on patterns
- Saves: one big Excel with summary + one detailed report per teacher
"""

import json
import os
import duckdb
from datetime import datetime
from collections import Counter
from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openai import OpenAI

load_dotenv()

OUTPUT_DIR = "output/teacher_reports"
os.makedirs(OUTPUT_DIR, exist_ok=True)


def load_results():
    with open('output/april_audit/results.json') as f:
        return json.load(f)


def load_lesson_detail(lesson_dir):
    """Load detailed analysis from report.json for cited quotes."""
    report_path = os.path.join('output/april_audit/lessons', lesson_dir, 'report.json')
    if os.path.exists(report_path):
        with open(report_path) as f:
            return json.load(f)
    return None


def find_lesson_dir(lesson):
    """Find the lesson directory based on date+teacher+id."""
    teacher = lesson.get('teacher', 'unknown')
    safe = "".join(c if c.isalnum() or c in " _-" else "" for c in teacher)[:20]
    date = lesson.get('date', '')
    lid = lesson.get('lesson_id', '')
    return f"{date}_{safe}_{lid}"


def aggregate_teacher(lessons):
    """Aggregate stats for one teacher's lessons."""
    pcts = [l['percentage'] for l in lessons]

    # Block averages
    block_scores = {i: [] for i in range(1, 8)}
    block_max = {1: 6, 2: 6, 3: 6, 4: 3, 5: 5, 6: 6, 7: 4}
    tone_scores = []

    # Collect criterion-level data: which criteria most often missed
    missed_criteria = {i: Counter() for i in range(1, 8)}
    found_criteria = {i: Counter() for i in range(1, 8)}
    quotes_by_block = {i: [] for i in range(1, 8)}
    tov_missed = Counter()
    tov_found = Counter()
    tone_violations = []

    for l in lessons:
        for i in range(1, 8):
            val = l.get(f'block_{i}', '')
            if '/' in val:
                try:
                    score = int(val.split('/')[0])
                    block_scores[i].append(score)
                except:
                    pass

        tov = l.get('tone', '')
        if '/' in tov:
            try:
                tone_scores.append(int(tov.split('/')[0]))
            except:
                pass

        # Load detailed report for each lesson
        lesson_dir = find_lesson_dir(l)
        detail = load_lesson_detail(lesson_dir)
        if detail:
            for block in detail.get('blocks', []):
                bid = block.get('id')
                if bid in range(1, 8):
                    for c in block.get('criteria', []):
                        cname = c.get('name', '')
                        if c.get('found') or c.get('score', 0) > 0:
                            found_criteria[bid][cname] += 1
                            if c.get('quote'):
                                quotes_by_block[bid].append({
                                    'criterion': cname,
                                    'quote': c['quote'],
                                    'date': l['date'],
                                })
                        else:
                            missed_criteria[bid][cname] += 1

            tov_data = detail.get('tone_of_voice', {})
            for c in tov_data.get('criteria', []):
                cname = c.get('name', '')
                if c.get('found') or c.get('score', 0) > 0:
                    tov_found[cname] += 1
                else:
                    tov_missed[cname] += 1

            for v in detail.get('penalties', {}).get('tone_violations', []):
                tone_violations.append({
                    'severity': v.get('severity', ''),
                    'description': v.get('description', ''),
                    'quote': v.get('quote', ''),
                    'date': l['date'],
                })

    # Trend
    sorted_lessons = sorted(lessons, key=lambda x: x['date'])
    if len(sorted_lessons) >= 4:
        first_half = sorted_lessons[:len(sorted_lessons)//2]
        second_half = sorted_lessons[len(sorted_lessons)//2:]
        first_avg = sum(l['percentage'] for l in first_half) / len(first_half)
        second_avg = sum(l['percentage'] for l in second_half) / len(second_half)
        trend = second_avg - first_avg
    else:
        trend = 0

    return {
        'lessons_count': len(lessons),
        'avg_pct': sum(pcts) / len(pcts) if pcts else 0,
        'min_pct': min(pcts) if pcts else 0,
        'max_pct': max(pcts) if pcts else 0,
        'trend': trend,
        'block_averages': {
            i: {
                'avg': sum(block_scores[i]) / len(block_scores[i]) if block_scores[i] else 0,
                'max': block_max[i],
            } for i in range(1, 8)
        },
        'tone_avg': sum(tone_scores) / len(tone_scores) if tone_scores else 0,
        'missed_criteria': {i: dict(missed_criteria[i].most_common()) for i in range(1, 8)},
        'found_criteria': {i: dict(found_criteria[i].most_common()) for i in range(1, 8)},
        'quotes_by_block': quotes_by_block,
        'tov_missed': dict(tov_missed.most_common()),
        'tov_found': dict(tov_found.most_common()),
        'tone_violations': tone_violations,
        'lessons': sorted_lessons,
    }


def generate_recommendations(teacher_name, agg, openai_client):
    """Generate personalized recommendations with GPT-4o-mini."""
    block_names = {
        1: 'Начало урока',
        2: 'Проверка ДЗ',
        3: 'Сопровождение нового материала',
        4: 'Общеклассная активность',
        5: 'Практика и индивидуальная коммуникация',
        6: 'Домашнее задание',
        7: 'Завершение урока',
    }

    # Build context for GPT
    context_lines = [
        f"Преподаватель: {teacher_name}",
        f"Уроков проверено: {agg['lessons_count']}",
        f"Средний балл: {agg['avg_pct']:.1f}% (от {agg['min_pct']:.1f}% до {agg['max_pct']:.1f}%)",
        f"Тренд: {'+' if agg['trend']>=0 else ''}{agg['trend']:.1f}пп ({'улучшается' if agg['trend']>2 else 'ухудшается' if agg['trend']<-2 else 'стабильно'})",
        "",
        "БАЛЛЫ ПО БЛОКАМ (среднее):",
    ]
    for i in range(1, 8):
        b = agg['block_averages'][i]
        context_lines.append(f"  Блок {i}. {block_names[i]}: {b['avg']:.1f}/{b['max']}")
    context_lines.append(f"  Tone of Voice: {agg['tone_avg']:.1f}/10")

    context_lines.append("\nЧТО ХРОНИЧЕСКИ НЕ ДЕЛАЕТСЯ (топ пропусков):")
    for i in range(1, 8):
        misses = agg['missed_criteria'][i]
        if misses:
            top3 = list(misses.items())[:3]
            for crit, count in top3:
                pct_missed = count / agg['lessons_count'] * 100
                if pct_missed >= 50:
                    context_lines.append(f"  [Блок {i}] {crit}: пропущено в {count}/{agg['lessons_count']} уроках ({pct_missed:.0f}%)")

    context_lines.append("\nЧТО СТАБИЛЬНО ПОЛУЧАЕТСЯ:")
    for i in range(1, 8):
        founds = agg['found_criteria'][i]
        if founds:
            top2 = list(founds.items())[:2]
            for crit, count in top2:
                pct_done = count / agg['lessons_count'] * 100
                if pct_done >= 70:
                    context_lines.append(f"  [Блок {i}] {crit}: выполняется в {count}/{agg['lessons_count']} уроках ({pct_done:.0f}%)")

    if agg['tone_violations']:
        context_lines.append("\nНАРУШЕНИЯ TONE OF VOICE:")
        for v in agg['tone_violations'][:5]:
            context_lines.append(f"  [{v['severity']}] {v['description']} (\"{v['quote'][:80]}\")")

    # Sample quotes from successful blocks
    context_lines.append("\nПРИМЕРЫ УДАЧНЫХ МОМЕНТОВ ИЗ ЗАПИСЕЙ:")
    for i in range(1, 8):
        quotes = agg['quotes_by_block'][i][:1]
        for q in quotes:
            context_lines.append(f"  [Блок {i}] {q['criterion']}: \"{q['quote'][:100]}\"")

    context = "\n".join(context_lines)

    prompt = f"""Ты — опытный методист школы. На основе данных аудита уроков преподавателя сформулируй РАСШИРЕННЫЕ ПЕРСОНАЛЬНЫЕ РЕКОМЕНДАЦИИ.

{context}

Сформулируй ответ строго в JSON формате:
{{
  "summary": "Краткое резюме о преподавателе в 2-3 предложениях",
  "strengths": ["сильная сторона 1 с обоснованием", "сильная сторона 2", ...],
  "critical_issues": ["критическая проблема 1 с конкретными цифрами", "проблема 2", ...],
  "what_to_start": ["конкретное действие 1 которое нужно НАЧАТЬ делать", "действие 2", ...],
  "what_to_stop": ["что нужно ПРЕКРАТИТЬ или избегать", ...],
  "what_to_improve": ["что выполняется но требует улучшения", ...],
  "specific_phrases_to_use": ["конкретные фразы по регламенту которые преподавателю стоит начать использовать"],
  "priority_action": "Самое главное на чём нужно сфокусироваться в ближайшую неделю",
  "long_term_focus": "На что обратить внимание в долгосрочной перспективе"
}}

Рекомендации должны быть конкретными, с цифрами и применимыми. Опирайся на регламент CAP Education и его 7 блоков. Отвечай ТОЛЬКО валидным JSON, без markdown."""

    response = openai_client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.3,
        max_tokens=2500,
    )

    raw = response.choices[0].message.content.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0]

    try:
        return json.loads(raw)
    except:
        return {"raw": raw, "parse_error": True}


def export_summary_excel(teachers_data, path):
    """One sheet — summary table for all teachers."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'Сводка'

    header_font = Font(bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='2F5496', end_color='2F5496', fill_type='solid')
    good_fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
    warn_fill = PatternFill(start_color='FFEB9C', end_color='FFEB9C', fill_type='solid')
    bad_fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
    thin = Border(left=Side(style='thin'), right=Side(style='thin'),
                  top=Side(style='thin'), bottom=Side(style='thin'))

    headers = ['#', 'Преподаватель', 'Уроков', 'Средний %', 'Min', 'Max', 'Тренд',
               'Б1', 'Б2', 'Б3', 'Б4', 'Б5', 'Б6', 'Б7', 'ToV',
               'Главный приоритет', 'Резюме']

    for col, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=col, value=h)
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal='center', wrap_text=True)
        c.border = thin

    for i, td in enumerate(teachers_data):
        row = i + 2
        agg = td['agg']
        rec = td['recommendations']
        avg = agg['avg_pct']

        data = [
            i + 1, td['name'], agg['lessons_count'],
            round(avg, 1), round(agg['min_pct'], 1), round(agg['max_pct'], 1),
            f"{'+' if agg['trend']>=0 else ''}{agg['trend']:.1f}",
        ]
        for j in range(1, 8):
            b = agg['block_averages'][j]
            data.append(f"{b['avg']:.1f}/{b['max']}")
        data.append(f"{agg['tone_avg']:.1f}/10")
        data.append(rec.get('priority_action', '') if isinstance(rec, dict) else '')
        data.append(rec.get('summary', '') if isinstance(rec, dict) else '')

        for col, val in enumerate(data, 1):
            c = ws.cell(row=row, column=col, value=val)
            c.border = thin
            c.alignment = Alignment(wrap_text=True, vertical='top')
            if col == 4:
                if avg >= 60:
                    c.fill = good_fill
                elif avg >= 30:
                    c.fill = warn_fill
                else:
                    c.fill = bad_fill

    widths = [4, 30, 8, 10, 8, 8, 8, 7, 7, 7, 7, 7, 7, 7, 8, 50, 50]
    for col, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + col) if col <= 26 else 'A' + chr(64 + col - 26)].width = w

    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:Q{len(teachers_data)+1}'
    wb.save(path)


def export_teacher_detail(teacher_name, agg, rec, path):
    """One Excel file per teacher with full details."""
    wb = Workbook()

    # Sheet 1: Summary
    ws = wb.active
    ws.title = 'Сводка'

    header_font = Font(bold=True, color='FFFFFF', size=12)
    header_fill = PatternFill(start_color='2F5496', end_color='2F5496', fill_type='solid')
    title_font = Font(bold=True, size=14)
    section_font = Font(bold=True, size=12, color='2F5496')
    thin = Border(left=Side(style='thin'), right=Side(style='thin'),
                  top=Side(style='thin'), bottom=Side(style='thin'))

    ws['A1'] = f"Отчёт по преподавателю: {teacher_name}"
    ws['A1'].font = title_font
    ws.merge_cells('A1:E1')

    row = 3
    info = [
        ('Уроков проверено', agg['lessons_count']),
        ('Средний балл', f"{agg['avg_pct']:.1f}%"),
        ('Лучший урок', f"{agg['max_pct']:.1f}%"),
        ('Худший урок', f"{agg['min_pct']:.1f}%"),
        ('Тренд', f"{'+' if agg['trend']>=0 else ''}{agg['trend']:.1f}пп"),
    ]
    for label, value in info:
        ws.cell(row=row, column=1, value=label).font = Font(bold=True)
        ws.cell(row=row, column=2, value=value)
        row += 1

    row += 1
    ws.cell(row=row, column=1, value="БАЛЛЫ ПО БЛОКАМ").font = section_font
    row += 1
    block_names = {
        1: 'Начало урока', 2: 'Проверка ДЗ', 3: 'Новый материал',
        4: 'Активность', 5: 'Индивидуальная работа',
        6: 'Домашнее задание', 7: 'Завершение урока'
    }
    for i in range(1, 8):
        b = agg['block_averages'][i]
        ws.cell(row=row, column=1, value=f"Блок {i}. {block_names[i]}")
        ws.cell(row=row, column=2, value=f"{b['avg']:.1f}/{b['max']}")
        pct = b['avg'] / b['max'] * 100 if b['max'] else 0
        cell = ws.cell(row=row, column=3, value=f"{pct:.0f}%")
        if pct >= 70:
            cell.fill = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
        elif pct >= 40:
            cell.fill = PatternFill(start_color='FFEB9C', end_color='FFEB9C', fill_type='solid')
        else:
            cell.fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
        row += 1
    ws.cell(row=row, column=1, value="Tone of Voice")
    ws.cell(row=row, column=2, value=f"{agg['tone_avg']:.1f}/10")
    row += 2

    if isinstance(rec, dict) and not rec.get('parse_error'):
        ws.cell(row=row, column=1, value="РЕЗЮМЕ").font = section_font
        row += 1
        ws.cell(row=row, column=1, value=rec.get('summary', ''))
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical='top')
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        ws.row_dimensions[row].height = 60
        row += 2

        for section_key, section_title in [
            ('strengths', 'СИЛЬНЫЕ СТОРОНЫ'),
            ('critical_issues', 'КРИТИЧЕСКИЕ ПРОБЛЕМЫ'),
            ('what_to_start', 'ЧТО НАЧАТЬ ДЕЛАТЬ'),
            ('what_to_stop', 'ЧТО ПРЕКРАТИТЬ / ИЗБЕГАТЬ'),
            ('what_to_improve', 'ЧТО УЛУЧШИТЬ'),
            ('specific_phrases_to_use', 'КОНКРЕТНЫЕ ФРАЗЫ ДЛЯ ИСПОЛЬЗОВАНИЯ'),
        ]:
            items = rec.get(section_key, [])
            if items:
                ws.cell(row=row, column=1, value=section_title).font = section_font
                row += 1
                for item in items:
                    ws.cell(row=row, column=1, value=f"  • {item}")
                    ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical='top')
                    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
                    ws.row_dimensions[row].height = 35
                    row += 1
                row += 1

        ws.cell(row=row, column=1, value="ГЛАВНЫЙ ПРИОРИТЕТ НА НЕДЕЛЮ").font = section_font
        row += 1
        ws.cell(row=row, column=1, value=rec.get('priority_action', ''))
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical='top')
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        ws.row_dimensions[row].height = 60
        row += 2

        ws.cell(row=row, column=1, value="ДОЛГОСРОЧНЫЙ ФОКУС").font = section_font
        row += 1
        ws.cell(row=row, column=1, value=rec.get('long_term_focus', ''))
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=True, vertical='top')
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=5)
        ws.row_dimensions[row].height = 60

    ws.column_dimensions['A'].width = 35
    ws.column_dimensions['B'].width = 15
    ws.column_dimensions['C'].width = 12
    ws.column_dimensions['D'].width = 12
    ws.column_dimensions['E'].width = 50

    # Sheet 2: Lessons table
    ws2 = wb.create_sheet('Уроки')
    ws2.append(['Дата', 'Группа', '%', 'Б1', 'Б2', 'Б3', 'Б4', 'Б5', 'Б6', 'Б7', 'ToV', 'Резюме', 'Ссылка'])
    for c in ws2[1]:
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = header_fill
    for l in agg['lessons']:
        ws2.append([
            l.get('date', ''), l.get('group', ''),
            round(l.get('percentage', 0), 1),
            l.get('block_1', ''), l.get('block_2', ''), l.get('block_3', ''),
            l.get('block_4', ''), l.get('block_5', ''), l.get('block_6', ''),
            l.get('block_7', ''), l.get('tone', ''),
            l.get('summary', '')[:200], l.get('link', ''),
        ])
    for col_letter, w in zip('ABCDEFGHIJKLM', [12, 30, 7, 6, 6, 6, 6, 6, 6, 6, 7, 60, 50]):
        ws2.column_dimensions[col_letter].width = w
    ws2.freeze_panes = 'A2'

    wb.save(path)


def main():
    results = load_results()
    ok = [x for x in results if not x.get('error') and x.get('percentage', 0) > 0]

    by_teacher = {}
    for x in ok:
        t = x.get('teacher', 'unknown')
        by_teacher.setdefault(t, []).append(x)

    print(f"Преподавателей: {len(by_teacher)} | Уроков: {len(ok)}")

    openai_key = os.getenv('OPENAI_API_KEY')
    client = OpenAI(api_key=openai_key)

    teachers_data = []

    sorted_teachers = sorted(by_teacher.items(), key=lambda x: -len(x[1]))

    for idx, (teacher_name, lessons) in enumerate(sorted_teachers):
        print(f"[{idx+1}/{len(sorted_teachers)}] {teacher_name} — {len(lessons)} уроков...")

        agg = aggregate_teacher(lessons)
        recommendations = generate_recommendations(teacher_name, agg, client)

        teachers_data.append({
            'name': teacher_name,
            'agg': agg,
            'recommendations': recommendations,
        })

        # Save individual report
        safe_name = "".join(c if c.isalnum() or c in " _-" else "" for c in teacher_name)[:30]
        path = os.path.join(OUTPUT_DIR, f"{safe_name}.xlsx")
        export_teacher_detail(teacher_name, agg, recommendations, path)
        print(f"  -> {path}")

    # Summary excel
    summary_path = os.path.join(OUTPUT_DIR, 'СВОДКА_по_преподавателям.xlsx')
    export_summary_excel(teachers_data, summary_path)
    print(f"\nСводка: {summary_path}")
    print(f"Все отчёты в: {OUTPUT_DIR}/")


if __name__ == '__main__':
    main()
