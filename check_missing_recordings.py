#!/usr/bin/env python3
"""
Daily report: which teachers haven't uploaded recording links for their past lessons.
Checks lessons that already happened (status=3 = conducted) but have no GDrive link
in note/homework/topic fields.
"""

import duckdb
import os
from datetime import date, datetime, timedelta
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side


def find_missing_recordings(date_from: date, date_to: date, db_path: str = None):
    """Find conducted lessons without recording links."""
    if db_path is None:
        db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "warehouse", "data", "warehouse.db")

    con = duckdb.connect(db_path, read_only=True)

    # Conducted lessons (status=3) without GDrive links
    rows = con.execute("""
        SELECT
            l.id AS lesson_id,
            l.date,
            l.time_from,
            l.note,
            l.homework,
            l.topic,
            t.name AS teacher,
            g.name AS group_name
        FROM lessons l
        LEFT JOIN teachers t ON t.id = CONCAT(l.teacher_ids, '_b', CAST(l.branch AS VARCHAR))
        LEFT JOIN groups g ON g.id = CONCAT(l.group_id, '_b', CAST(l.branch AS VARCHAR))
        WHERE l.status = 3
          AND l.date >= ?
          AND l.date <= ?
          AND COALESCE(l.note, '') NOT LIKE '%drive.google.com/file/d/%'
          AND COALESCE(l.homework, '') NOT LIKE '%drive.google.com/file/d/%'
          AND COALESCE(l.topic, '') NOT LIKE '%drive.google.com/file/d/%'
          AND t.name IS NOT NULL
        ORDER BY t.name, l.date
    """, [date_from, date_to]).fetchall()

    con.close()

    columns = ['lesson_id', 'date', 'time_from', 'note', 'homework', 'topic', 'teacher', 'group']
    return [dict(zip(columns, r)) for r in rows]


def aggregate_by_teacher(missing):
    """Group missing lessons by teacher."""
    by_teacher = {}
    for m in missing:
        t = m['teacher']
        if t not in by_teacher:
            by_teacher[t] = {'teacher': t, 'lessons': [], 'count': 0, 'groups': set()}
        by_teacher[t]['lessons'].append(m)
        by_teacher[t]['count'] += 1
        if m.get('group'):
            by_teacher[t]['groups'].add(m['group'])

    for t in by_teacher.values():
        t['groups'] = list(t['groups'])
    return sorted(by_teacher.values(), key=lambda x: -x['count'])


def export_excel(by_teacher, output_path):
    """Save report to Excel."""
    wb = Workbook()
    ws = wb.active
    ws.title = 'Без записей'

    header_font = Font(bold=True, color='FFFFFF', size=11)
    header_fill = PatternFill(start_color='C00000', end_color='C00000', fill_type='solid')
    bad_fill = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
    warn_fill = PatternFill(start_color='FFEB9C', end_color='FFEB9C', fill_type='solid')
    thin = Border(left=Side(style='thin'), right=Side(style='thin'),
                  top=Side(style='thin'), bottom=Side(style='thin'))

    headers = ['#', 'Преподаватель', 'Уроков без записи', 'Группы', 'Даты пропущенных уроков']
    for col, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=col, value=h)
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal='center', wrap_text=True)
        c.border = thin

    for i, t in enumerate(by_teacher):
        row = i + 2
        dates = sorted(set(str(l['date']) for l in t['lessons']))
        groups = '; '.join(sorted(t['groups'])) if t['groups'] else ''
        data = [i + 1, t['teacher'], t['count'], groups, ', '.join(dates)]

        for col, val in enumerate(data, 1):
            c = ws.cell(row=row, column=col, value=val)
            c.border = thin
            c.alignment = Alignment(wrap_text=True, vertical='top')
            if col == 3:
                if t['count'] >= 5:
                    c.fill = bad_fill
                elif t['count'] >= 2:
                    c.fill = warn_fill

    widths = [4, 32, 18, 40, 60]
    for col, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + col)].width = w

    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:E{len(by_teacher)+1}'
    wb.save(output_path)


def main():
    import sys

    # Default: last 7 days
    days_back = int(sys.argv[1]) if len(sys.argv) > 1 else 7

    today = date.today()
    date_from = today - timedelta(days=days_back)
    # Don't include today (lessons might still be uploading)
    date_to = today - timedelta(days=1)

    print(f"=" * 70)
    print(f"  ОТЧЁТ: Преподаватели без записей уроков")
    print(f"  Период: {date_from} → {date_to}")
    print(f"=" * 70)

    missing = find_missing_recordings(date_from, date_to)
    by_teacher = aggregate_by_teacher(missing)

    print(f"\nВсего уроков без записи: {len(missing)}")
    print(f"Преподавателей с пропусками: {len(by_teacher)}\n")

    if by_teacher:
        print(f"{'#':>3} {'Преподаватель':<35} {'Пропущ.':>8} Группы")
        print(f"{'-'*3} {'-'*35} {'-'*8} {'-'*30}")
        for i, t in enumerate(by_teacher):
            groups = '; '.join(t['groups'][:2])[:50] if t['groups'] else ''
            print(f"{i+1:>3} {t['teacher'][:33]:<35} {t['count']:>8} {groups}")

    # Save Excel
    output_dir = "output/missing_recordings"
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d")
    excel_path = os.path.join(output_dir, f"missing_recordings_{timestamp}.xlsx")
    export_excel(by_teacher, excel_path)
    print(f"\nExcel: {excel_path}")


if __name__ == '__main__':
    main()
