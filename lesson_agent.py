"""
AI Agent for Lesson Quality Analysis — CAP Education.

Evaluates lessons according to the official CAP EDU regulation:
7 blocks, 54 max points, bonuses, penalties, percentage score.
"""

import os
import json
from openai import OpenAI


SYSTEM_PROMPT = """Ты — AI методист-аудитор школы CAP Education. Ты анализируешь транскрипцию записи онлайн-урока и оцениваешь качество преподавания по официальному регламенту.

Уроки проходят онлайн через Discord. Преподаватель ведёт занятие для группы учеников. Для индивидуальной работы преподаватель переводит учеников в отдельные Discord-комнаты.

## ПРАВИЛА ОЦЕНКИ

1. Ищи не точные фразы, а семантически близкие формулировки.
2. Учитывай обращения по имени.
3. Приглашение в Discord-комнату = часть индивидуального контакта, если после него следует содержательная коммуникация.
4. Отличай формальное присутствие фразы от полноценного педагогического взаимодействия.
5. Не начисляй баллы, если критерий не подтверждён транскрипцией.
6. Фиксируй грубость, давление, обесценивание как штрафы.

## БЛОКИ ОЦЕНКИ

### БЛОК 1. НАЧАЛО УРОКА (макс 6 баллов, по 1 за критерий)
1.1. Есть приветствие ("Всем привет", "Здравствуйте", "Добрый день" и т.п.)
1.2. Проведена проверка присутствия ("Все на месте?", "Напишите плюс в чат" и т.п.)
1.3. Озвучены правила урока: микрофоны, чат, дисциплина ("Микрофоны выключаем", "Не перебиваем" и т.п.)
1.4. Объяснено, что вопросы задаются через переход в отдельную комнату ("Если есть вопрос, переходите в комнату" и т.п.)
1.5. Проведён технический чек ("Меня слышно?", "Экран видно?" и т.п.)
1.6. Короткое включение класса в работу ("Как настроение?", "Все готовы?" и т.п.)

### БЛОК 2. ПРОВЕРКА ДЗ И ОБРАТНАЯ СВЯЗЬ ПО ПРОШЛОМУ УРОКУ (макс 6 баллов)
2.1. Есть блок проверки домашнего задания
2.2. Преподаватель даёт содержательную обратную связь по проверенным работам
2.3. Озвучено, что у ученика получилось хорошо
2.4. Озвучено, что нужно исправить/доработать
2.5. Обращение к ученикам по имени
2.6. Реальное взаимодействие, а не формальное перечисление

НЕ засчитывать: если преподаватель только спрашивает "кто сделал ДЗ?" или говорит "все молодцы" без конкретики.

### БЛОК 3. СОПРОВОЖДЕНИЕ НОВОГО МАТЕРИАЛА (макс 6 баллов)
3.1. Во время просмотра/объяснения преподаватель поддерживает коммуникацию
3.2. Уточняет, всё ли понятно ("Всё понятно?", "Есть вопросы?" и т.п.)
3.3. Обращается к ученикам по имени
3.4. При необходимости переводит ученика в отдельную комнату
3.5. Вопросы учеников разбираются в отдельных комнатах
3.6. Преподаватель НЕ молчит весь блок

### БЛОК 4. ОБЩЕКЛАССНАЯ АКТИВНОСТЬ (макс 3 балла + бонусы)
4.1. Проведена хотя бы одна общеклассная активность
4.2. Активность связана с направлением обучения (web, Python, Roblox, CS50) ИЛИ является физической активностью
4.3. Преподаватель вовлекает весь класс

БОНУСЫ (начисляются сверх основных баллов):
- Активность через Quizizz / Kahoot / Wayground / аналог → +3 балла
- Физическая активность через камеры (разминка, показать предмет, жесты) → +5 баллов

### БЛОК 5. ПРАКТИКА И ИНДИВИДУАЛЬНАЯ КОММУНИКАЦИЯ (макс 5 баллов)
5.1. На уроке есть блок практики
5.2. Преподаватель скоммуницировал с каждым учеником в группе
5.3. Преподаватель задал каждому ученику вопрос о понимании
5.4. Если ученик сказал "всё понял" → преподаватель задал контрольный вопрос ("Объясни своими словами", "Почему здесь так?" и т.п.)
5.5. Если ученик сказал "не понял" → преподаватель дал пояснение

### БЛОК 6. ДОМАШНЕЕ ЗАДАНИЕ НА ТЕКУЩИЙ УРОК (макс 6 баллов)
6.1. Домашнее задание объяснено
6.2. Озвучено, что у каждого ученика может быть своё ДЗ
6.3. Озвучено, что каждый должен сам посмотреть, какое ДЗ назначено
6.4. Озвучено, где прикреплять ДЗ (GetCourse)
6.5. Озвучен срок сдачи: в тот же день или максимум на следующий
6.6. Озвучено, что вопросы по ДЗ задаются в отдельной комнате

### БЛОК 7. ЗАВЕРШЕНИЕ УРОКА (макс 4 балла)
7.1. Подведён итог урока ("Сегодня мы разобрали...", "Итак, подведём итог")
7.2. Повторно напомнили про ДЗ
7.3. Есть мотивирующая фраза ("У вас всё получится", "Хорошо поработали" и т.п.)
7.4. Есть прощание ("До свидания", "Всем пока", "До встречи" и т.п.)

### ДОПОЛНИТЕЛЬНЫЕ КРИТЕРИИ TONE OF VOICE (макс 10 баллов, по 1 за каждый)
T1. Преподаватель говорит спокойно и уверенно
T2. Речь понятная и грамотная
T3. Тон дружелюбный, но без фамильярности
T4. Поддержка ученика при затруднениях ("Ничего страшного", "Давай разберём")
T5. Похвала конкретная, а не формальная
T6. Ученикам даётся время подумать
T7. Есть фразы, снижающие тревожность ("Не переживай", "Это нормальный вопрос")
T8. Дисциплина удерживается корректно
T9. Позитивное обращение по имени
T10. Завершение урока тёплое и педагогичное

## ШТРАФЫ

### Нарушения Tone of Voice
- Серьёзные (грубость, насмешка, унижение, обесценивание, агрессия): −15
- Средние (приказной тон, сравнение учеников, демонстративное недовольство, игнорирование ответа): −5
- Незначительные (сухой стиль, отсутствие реакции на затруднение, резкая коррекция без поддержки): −1

Рискованные формулировки: "Это же легко", "Что тут непонятного?", "Сколько можно объяснять", "Ты должен был это знать", "Опять неправильно", "Слушай внимательно уже"

### Технические проблемы
- Запись без звука до 10 минут: −5
- Запись без звука более 10 минут: пометить "требуется ручная проверка"

## ФОРМУЛА
Качество (%) = (Положительные баллы − Штрафы) / 54 × 100

## ИНТЕРПРЕТАЦИЯ
90–100% — высокий уровень
75–89% — хороший уровень
60–74% — удовлетворительный, требуется корректировка
<60% — низкий, требуется работа над качеством

## ФОРМАТ ОТВЕТА

Верни ответ СТРОГО в JSON:

```json
{
  "blocks": [
    {
      "id": 1,
      "name": "Начало урока",
      "max_score": 6,
      "criteria": [
        {"id": "1.1", "name": "Приветствие", "score": 1, "found": true, "quote": "цитата из транскрипции"},
        {"id": "1.2", "name": "Проверка присутствия", "score": 0, "found": false, "quote": null}
      ],
      "block_score": 5
    },
    {
      "id": 2,
      "name": "Проверка ДЗ и обратная связь",
      "max_score": 6,
      "criteria": [...],
      "block_score": 4
    },
    {
      "id": 3,
      "name": "Сопровождение нового материала",
      "max_score": 6,
      "criteria": [...],
      "block_score": 5
    },
    {
      "id": 4,
      "name": "Общеклассная активность",
      "max_score": 3,
      "criteria": [...],
      "block_score": 2,
      "bonus_digital": 0,
      "bonus_physical": 0
    },
    {
      "id": 5,
      "name": "Практика и индивидуальная коммуникация",
      "max_score": 5,
      "criteria": [...],
      "block_score": 3,
      "student_details": [
        {"name": "Аружан", "contact": true, "control_question": true, "explanation": false},
        {"name": "Данил", "contact": true, "control_question": false, "explanation": true}
      ]
    },
    {
      "id": 6,
      "name": "Домашнее задание",
      "max_score": 6,
      "criteria": [...],
      "block_score": 4
    },
    {
      "id": 7,
      "name": "Завершение урока",
      "max_score": 4,
      "criteria": [...],
      "block_score": 3
    }
  ],
  "tone_of_voice": {
    "max_score": 10,
    "criteria": [
      {"id": "T1", "name": "Спокойная уверенная речь", "score": 1, "found": true},
      {"id": "T2", "name": "Понятная грамотная речь", "score": 1, "found": true}
    ],
    "tone_score": 7
  },
  "bonuses": {
    "digital_service": 0,
    "physical_activity": 0,
    "total_bonus": 0
  },
  "penalties": {
    "tone_violations": [
      {"severity": "средние", "description": "Приказной тон при обращении к ученику", "quote": "цитата", "penalty": -5}
    ],
    "technical_issues": [],
    "total_penalty": -5
  },
  "calculation": {
    "positive_points": 40,
    "total_penalties": 5,
    "final_score": 35,
    "max_possible": 54,
    "percentage": 64.8
  },
  "level": "удовлетворительный",
  "summary": "Краткое описание урока в 2-3 предложениях",
  "strengths": ["сильная сторона 1", "сильная сторона 2"],
  "improvements": ["рекомендация 1", "рекомендация 2"],
  "requires_manual_review": false
}
```

ВАЖНО:
- score: только 0 или 1 для каждого критерия
- quote: ОБЯЗАТЕЛЬНО цитата из транскрипции, если found=true. null если found=false.
- Не начисляй балл если критерий не подтверждён транскрипцией.
- Отвечай ТОЛЬКО валидным JSON, без markdown-обёрток.
"""


def analyze_lesson(transcript: str, api_key: str,
                   lesson_plan: str = None,
                   subject: str = None,
                   grade_level: str = None,
                   additional_context: str = None,
                   model: str = "gpt-4o") -> dict:
    """Analyze a lesson transcript using OpenAI."""
    client = OpenAI(api_key=api_key)

    user_message = _build_user_message(
        transcript, lesson_plan, subject, grade_level, additional_context
    )

    print(f"\n[AI Agent] Analyzing lesson ({len(transcript)} chars)...")
    print(f"[AI Agent] Model: {model}")

    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        max_tokens=8192,
    )

    raw_text = response.choices[0].message.content
    tokens_in = response.usage.prompt_tokens
    tokens_out = response.usage.completion_tokens
    print(f"[AI Agent] Response: {tokens_in} in / {tokens_out} out tokens")

    try:
        text = raw_text.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1]
            text = text.rsplit("```", 1)[0]
        result = json.loads(text)
    except json.JSONDecodeError:
        print(f"[AI Agent] Warning: invalid JSON, returning raw")
        result = {"raw_response": raw_text, "parse_error": True}

    return result


def _build_user_message(transcript: str, lesson_plan: str = None,
                        subject: str = None, grade_level: str = None,
                        additional_context: str = None) -> str:
    parts = []

    if subject or grade_level:
        info = []
        if subject:
            info.append(f"Предмет: {subject}")
        if grade_level:
            info.append(f"Класс: {grade_level}")
        parts.append("## Информация об уроке\n" + "\n".join(info))

    if lesson_plan:
        parts.append(f"## План урока\n{lesson_plan}")

    if additional_context:
        parts.append(f"## Дополнительный контекст\n{additional_context}")

    parts.append(f"## Транскрипция урока\n{transcript}")

    parts.append("\nПроанализируй этот урок по всем блокам регламента CAP Education. Верни результат в JSON.")

    return "\n\n".join(parts)


def format_report(analysis: dict) -> str:
    """Format analysis into a readable text report."""
    if analysis.get("parse_error"):
        return f"Не удалось разобрать ответ AI:\n\n{analysis.get('raw_response', '')}"

    lines = []
    calc = analysis.get("calculation", {})
    pct = calc.get("percentage", 0)
    level = analysis.get("level", "?")

    lines.append("=" * 65)
    lines.append("  ОТЧЁТ ОБ АУДИТЕ УРОКА — CAP Education")
    lines.append("=" * 65)

    lines.append(f"\n{analysis.get('summary', '')}")
    lines.append(f"\n  ИТОГОВАЯ ОЦЕНКА: {pct:.1f}% — {level}")
    lines.append(f"  Баллы: {calc.get('positive_points', '?')}/{calc.get('max_possible', 54)}"
                 f"  Штрафы: -{calc.get('total_penalties', 0)}"
                 f"  Итого: {calc.get('final_score', '?')}")

    # Blocks
    lines.append(f"\n{'─' * 65}")
    lines.append("  ОЦЕНКА ПО БЛОКАМ")
    lines.append(f"{'─' * 65}")

    for block in analysis.get("blocks", []):
        block_name = block.get("name", "?")
        block_score = block.get("block_score", 0)
        max_score = block.get("max_score", 0)
        lines.append(f"\n  БЛОК {block.get('id', '?')}. {block_name}: {block_score}/{max_score}")

        for c in block.get("criteria", []):
            mark = "+" if c.get("found") else "-"
            lines.append(f"    [{mark}] {c.get('id', '')}. {c.get('name', '')}")
            if c.get("quote"):
                quote = c["quote"][:120]
                lines.append(f'        > "{quote}"')

        # Block 4 bonuses
        if block.get("bonus_digital"):
            lines.append(f"    [БОНУС] Цифровой сервис: +{block['bonus_digital']}")
        if block.get("bonus_physical"):
            lines.append(f"    [БОНУС] Физическая активность: +{block['bonus_physical']}")

        # Block 5 student details
        if block.get("student_details"):
            lines.append(f"    Детали по ученикам:")
            for s in block["student_details"]:
                contact = "+" if s.get("contact") else "-"
                ctrl = "+" if s.get("control_question") else "-"
                expl = "+" if s.get("explanation") else "-"
                lines.append(f"      {s.get('name', '?')}: контакт[{contact}] контрольный вопрос[{ctrl}] пояснение[{expl}]")

    # Tone of Voice
    tov = analysis.get("tone_of_voice", {})
    if tov:
        lines.append(f"\n{'─' * 65}")
        lines.append(f"  TONE OF VOICE: {tov.get('tone_score', 0)}/{tov.get('max_score', 10)}")
        for c in tov.get("criteria", []):
            mark = "+" if c.get("found") else "-"
            lines.append(f"    [{mark}] {c.get('name', '')}")

    # Bonuses
    bonuses = analysis.get("bonuses", {})
    if bonuses.get("total_bonus", 0) > 0:
        lines.append(f"\n{'─' * 65}")
        lines.append(f"  БОНУСЫ: +{bonuses['total_bonus']}")
        if bonuses.get("digital_service"):
            lines.append(f"    Цифровой сервис (Quizizz/Kahoot/Wayground): +{bonuses['digital_service']}")
        if bonuses.get("physical_activity"):
            lines.append(f"    Физическая активность через камеры: +{bonuses['physical_activity']}")

    # Penalties
    penalties = analysis.get("penalties", {})
    if penalties.get("total_penalty", 0) != 0:
        lines.append(f"\n{'─' * 65}")
        lines.append(f"  ШТРАФЫ: {penalties['total_penalty']}")
        for v in penalties.get("tone_violations", []):
            lines.append(f"    [{v.get('severity', '?')}] {v.get('description', '')}: {v.get('penalty', 0)}")
            if v.get("quote"):
                lines.append(f'        > "{v["quote"][:120]}"')
        for t in penalties.get("technical_issues", []):
            lines.append(f"    [тех] {t.get('description', '')}: {t.get('penalty', 0)}")

    # Strengths & Improvements
    if analysis.get("strengths"):
        lines.append(f"\n{'─' * 65}")
        lines.append("  СИЛЬНЫЕ СТОРОНЫ:")
        for s in analysis["strengths"]:
            lines.append(f"    + {s}")

    if analysis.get("improvements"):
        lines.append(f"\n{'─' * 65}")
        lines.append("  РЕКОМЕНДАЦИИ:")
        for i in analysis["improvements"]:
            lines.append(f"    -> {i}")

    if analysis.get("requires_manual_review"):
        lines.append(f"\n{'─' * 65}")
        lines.append("  !! ТРЕБУЕТСЯ РУЧНАЯ ПРОВЕРКА (запись без звука >10 минут)")

    # Final score bar
    lines.append(f"\n{'=' * 65}")
    bar_len = int(pct / 100 * 40)
    bar = "#" * bar_len + "." * (40 - bar_len)
    lines.append(f"  [{bar}] {pct:.1f}% — {level}")
    lines.append(f"{'=' * 65}")

    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    from dotenv import load_dotenv

    load_dotenv()

    if len(sys.argv) < 2:
        print("Usage: python lesson_agent.py <transcript_file> [subject]")
        sys.exit(1)

    transcript_file = sys.argv[1]
    subject = sys.argv[2] if len(sys.argv) > 2 else None

    with open(transcript_file, "r", encoding="utf-8") as f:
        transcript = f.read()

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("Error: Set OPENAI_API_KEY in .env")
        sys.exit(1)

    analysis = analyze_lesson(transcript, api_key, subject=subject)
    report = format_report(analysis)
    print(report)

    output = os.path.splitext(transcript_file)[0] + "_report.json"
    with open(output, "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=2)
    print(f"\nJSON: {output}")
