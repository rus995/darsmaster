# DarsMaster — AI Lesson Quality Audit

AI-платформа для автоматического аудита онлайн-уроков. Анализирует записи занятий по официальному регламенту школы и формирует детальные отчёты по каждому преподавателю.

> Built for [CAP Education](https://capedu.kz) — школа программирования в Казахстане.

## Что делает

```
Google Drive ссылка на запись
    ↓ скачивание (gdown с cookies)
    ↓ FFmpeg: извлечение аудио + обрезка тишины (-90% длительности)
    ↓ Whisper large-v3-turbo (русский) / Yandex SpeechKit KZ (казахский)
    ↓ OpenAI GPT-4o-mini: анализ по регламенту (7 блоков, 54 балла)
    ↓ Excel-отчёт с цитатами и рекомендациями
```

## Архитектура

```
darsmaster/
├── april_full_audit.py      # Главный скрипт массовой обработки
├── alfacrm_source.py        # Чтение ссылок из AlfaCRM (DuckDB warehouse)
├── gdrive.py                # Скачивание с Google Drive (cookies)
├── audio_pipeline.py        # FFmpeg: извлечение аудио + обрезка тишины
├── transcriber.py           # Yandex SpeechKit KZ (gRPC streaming)
├── lesson_agent.py          # AI-агент с system prompt по регламенту
├── teacher_reports.py       # Генерация персональных отчётов
├── check_missing_recordings.py  # Ежедневный отчёт: кто не загрузил записи
├── auto_resume.sh           # Автоматический перезапуск при rate limit
└── reglament.txt            # Регламент CAP Education (7 блоков)
```

## Регламент оценки

7 блоков, 54 максимальных балла:

| Блок | Что проверяется | Макс |
|---|---|---|
| 1. Начало урока | Приветствие, проверка присутствия, правила, тех.чек | 6 |
| 2. Проверка ДЗ | Содержательная обратная связь по проверенным работам | 6 |
| 3. Сопровождение материала | Коммуникация во время объяснения, обращения по имени | 6 |
| 4. Общеклассная активность | Quizizz/Kahoot или физическая активность через камеру | 3 (+бонусы) |
| 5. Индивидуальная работа | Контакт с каждым учеником, контрольные вопросы | 5 |
| 6. Домашнее задание | Объяснение, сроки, где сдавать | 6 |
| 7. Завершение урока | Итог, мотивация, прощание | 4 |
| Tone of Voice | Спокойный тон, поддержка, грамотность | 10 |

Штрафы: −15 (грубость), −5 (приказной тон), −1 (сухость).

## Используемые технологии

- **Python 3.11**
- **FFmpeg** — извлечение аудио, обрезка тишины
- **mlx-whisper** — локальная транскрипция (Apple Silicon, large-v3-turbo)
- **Yandex SpeechKit KZ v3** — gRPC streaming для казахского языка
- **OpenAI GPT-4o-mini** — анализ по регламенту
- **DuckDB** — чтение из warehouse AlfaCRM
- **gdown + browser_cookie3** — скачивание с Google Drive с авторизацией
- **openpyxl** — генерация Excel-отчётов

## Настройка

1. Создай `.env` (скопируй из `.env.example`):
   ```
   YANDEX_API_KEY=...
   YANDEX_FOLDER_ID=...
   OPENAI_API_KEY=sk-...
   ```

2. Положи `credentials/authorized_key.json` (Yandex Cloud authorized key) для доступа к SpeechKit KZ через gRPC.

3. Установи зависимости:
   ```bash
   pip install -r requirements.txt
   brew install ffmpeg
   ```

## Запуск

**Один урок:**
```bash
python3 darsmaster.py "https://drive.google.com/file/d/.../view" --subject "Python"
```

**Массовый аудит за период:**
```bash
python3 april_full_audit.py
```

**Отчёты по каждому преподавателю:**
```bash
python3 teacher_reports.py
```

**Ежедневный отчёт о пропущенных записях:**
```bash
python3 check_missing_recordings.py 7  # за последние 7 дней
```

## Стоимость

| Компонент | Стоимость |
|---|---|
| Whisper local (mlx) | $0 |
| Yandex SpeechKit KZ | По гранту / тарифу |
| OpenAI GPT-4o-mini | ~$0.04 за урок |
| Google Drive download | $0 (с cookies) |

## Результаты на CAP Education

- Проверено **329 уроков** за апрель 2026
- **19 преподавателей** с детальными персональными отчётами
- Средний балл: 34.5%, лучший: 100%
- Выявлены системные проблемы: Блок 4 (общеклассная активность) — 0/3 у большинства

## Лицензия

MIT
