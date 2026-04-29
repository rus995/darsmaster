"""
AlfaCRM data source — pulls lesson recording links from the local DuckDB warehouse.

Connects to the existing CAP Education warehouse (../warehouse/data/warehouse.db)
and extracts Google Drive links that teachers attach to lessons.

This replaces manually navigating AlfaCRM → clicking lesson → copying the link.
"""

import os
import re
import duckdb
from datetime import date, datetime
from typing import Optional


# Default path to the warehouse database
DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "..", "warehouse", "data", "warehouse.db"
)


def get_connection(db_path: str = None) -> duckdb.DuckDBPyConnection:
    """Get a read-only connection to the warehouse."""
    path = db_path or DEFAULT_DB_PATH
    if not os.path.exists(path):
        raise FileNotFoundError(f"Warehouse DB not found: {path}")
    return duckdb.connect(path, read_only=True)


def extract_gdrive_links(text: str) -> list[str]:
    """Extract all Google Drive file links from a text field."""
    if not text:
        return []
    pattern = r'https://drive\.google\.com/file/d/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9?=&_-]*)*'
    return re.findall(pattern, text)


def get_lessons_with_recordings(
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    teacher_name: Optional[str] = None,
    subject: Optional[str] = None,
    branch: Optional[int] = None,
    limit: int = 50,
    db_path: str = None,
) -> list[dict]:
    """
    Get lessons that have Google Drive recording links.

    Args:
        date_from: start date filter
        date_to: end date filter
        teacher_name: filter by teacher name (partial match)
        subject: filter by subject name (partial match)
        branch: filter by branch ID
        limit: max number of results
        db_path: path to warehouse DB (optional)

    Returns:
        List of lesson dicts with recording links
    """
    con = get_connection(db_path)

    query = """
        SELECT
            l.id AS lesson_id,
            l.date,
            l.time_from,
            l.time_to,
            l.note,
            l.homework,
            l.topic,
            l.branch,
            t.name AS teacher_name,
            s.name AS subject_name,
            g.name AS group_name
        FROM lessons l
        LEFT JOIN teachers t
            ON t.id = CONCAT(l.teacher_ids, '_b', CAST(l.branch AS VARCHAR))
        LEFT JOIN subjects s
            ON l.subject_id = CAST(s.id AS VARCHAR)
        LEFT JOIN groups g
            ON l.group_id = CAST(g.id AS VARCHAR)
        WHERE (
            l.note LIKE '%drive.google.com/file/d/%'
            OR l.homework LIKE '%drive.google.com/file/d/%'
            OR l.topic LIKE '%drive.google.com/file/d/%'
        )
    """

    params = []

    if date_from:
        query += " AND l.date >= ?"
        params.append(date_from)
    if date_to:
        query += " AND l.date <= ?"
        params.append(date_to)
    if teacher_name:
        query += " AND t.name ILIKE ?"
        params.append(f"%{teacher_name}%")
    if subject:
        query += " AND s.name ILIKE ?"
        params.append(f"%{subject}%")
    if branch:
        query += " AND l.branch = ?"
        params.append(branch)

    query += " ORDER BY l.date DESC, l.time_from DESC"
    query += f" LIMIT {limit}"

    rows = con.execute(query, params).fetchall()
    columns = [
        "lesson_id", "date", "time_from", "time_to",
        "note", "homework", "topic", "branch",
        "teacher_name", "subject_name", "group_name"
    ]

    results = []
    for row in rows:
        lesson = dict(zip(columns, row))

        # Extract all Google Drive links from all text fields
        links = []
        for field in ["note", "homework", "topic"]:
            links.extend(extract_gdrive_links(lesson.get(field)))

        lesson["recording_links"] = list(set(links))  # deduplicate
        lesson["link_count"] = len(lesson["recording_links"])
        results.append(lesson)

    con.close()
    return results


def get_unaudited_lessons(
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    audited_lesson_ids: Optional[set] = None,
    db_path: str = None,
    limit: int = 50,
) -> list[dict]:
    """
    Get lessons with recordings that haven't been audited yet.

    Args:
        date_from: start date
        date_to: end date
        audited_lesson_ids: set of lesson IDs already processed
        db_path: path to warehouse DB
        limit: max results

    Returns:
        List of unaudited lessons with recording links
    """
    all_lessons = get_lessons_with_recordings(
        date_from=date_from,
        date_to=date_to,
        db_path=db_path,
        limit=limit * 2,  # fetch more to account for filtering
    )

    if audited_lesson_ids:
        all_lessons = [l for l in all_lessons if l["lesson_id"] not in audited_lesson_ids]

    return all_lessons[:limit]


def print_lessons_summary(lessons: list[dict]):
    """Print a summary table of lessons."""
    if not lessons:
        print("No lessons found.")
        return

    print(f"\n{'='*80}")
    print(f"{'Date':<12} {'Teacher':<30} {'Subject':<25} {'Links'}")
    print(f"{'-'*80}")

    for l in lessons:
        teacher = (l.get("teacher_name") or "?")[:28]
        subject = (l.get("subject_name") or "?")[:23]
        date_str = str(l["date"])
        links = l["link_count"]
        print(f"{date_str:<12} {teacher:<30} {subject:<25} {links}")

    print(f"{'='*80}")
    total_links = sum(l["link_count"] for l in lessons)
    print(f"Total: {len(lessons)} lessons, {total_links} recording links")


if __name__ == "__main__":
    import sys

    print("DarsMaster — AlfaCRM Lesson Recordings")
    print()

    # Parse simple CLI args
    date_from = None
    date_to = None
    teacher = None

    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--from" and i + 1 < len(args):
            date_from = date.fromisoformat(args[i + 1])
            i += 2
        elif args[i] == "--to" and i + 1 < len(args):
            date_to = date.fromisoformat(args[i + 1])
            i += 2
        elif args[i] == "--teacher" and i + 1 < len(args):
            teacher = args[i + 1]
            i += 2
        else:
            i += 1

    if not date_from:
        # Default: last 7 days
        from datetime import timedelta
        date_from = date.today() - timedelta(days=7)

    lessons = get_lessons_with_recordings(
        date_from=date_from,
        date_to=date_to,
        teacher_name=teacher,
    )

    print_lessons_summary(lessons)

    if lessons:
        print(f"\nFirst lesson links:")
        for link in lessons[0]["recording_links"]:
            print(f"  {link}")
