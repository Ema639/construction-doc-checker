# ТЗ vs Чертежи — LLM-пайплайн сравнения

Python-скрипт, который автоматически сравнивает техническое задание (DOCX)
с рабочей документацией (PDF-чертежи) и выдаёт структурированный Markdown-отчёт
о совпадениях и расхождениях.

## Как это работает

```
DOCX (ТЗ) ──┐
             ├──► LLM (Claude) ──► comparison_report.md
PDF-чертежи ─┘
```

1. **DOCX → Markdown** — `python-docx` извлекает текст и таблицы из ТЗ
2. **PDF → Markdown** — `PyMuPDF` извлекает встроенный текст; для страниц со
   спецификациями дополнительно запускается Claude Vision для точного разбора таблиц
3. **LLM-сравнение** — Claude сопоставляет требования ТЗ с данными чертежей
4. **Отчёт** — структурированный `comparison_report.md` с таблицами совпадений и расхождений

## Требования

- Python 3.9+
- Anthropic API key ([получить здесь](https://console.anthropic.com))
- `poppler` (для рендеринга PDF на macOS: `brew install poppler`)

## Установка

```bash
pip install -r requirements.txt
```

Скопируй `.env.example` в `.env` и вставь свой Anthropic API key:

```bash
cp .env.example .env
# открой .env и замени sk-ant-... на свой ключ
```

## Запуск

### Базовый запуск (данные из задания)

```bash
python main.py
```

### С явными путями

```bash
python main.py \
  --tz ТЗ_задание.docx \
  --drawings чертежи \
  --output comparison_report.md
```

### Только текстовое извлечение (без Vision API, быстрее)

```bash
python main.py --no-vision
```

### Сохранить промежуточные Markdown-файлы

```bash
python main.py --save-intermediate
```

## Все параметры

| Параметр | По умолчанию | Описание |
|---|---|---|
| `--tz` | `ТЗ_задание.docx` | Путь к DOCX с техническим заданием |
| `--drawings` | `чертежи` | Папка с PDF-чертежами |
| `--output` | `comparison_report.md` | Выходной файл отчёта |
| `--api-key` | `$ANTHROPIC_API_KEY` | Anthropic API key |
| `--extraction-model` | `claude-sonnet-4-6` | Модель для Vision-извлечения |
| `--comparison-model` | `claude-opus-4-6` | Модель для итогового сравнения |
| `--no-vision` | выкл | Отключить Vision (только PyMuPDF текст) |
| `--save-intermediate` | выкл | Сохранять промежуточные .md файлы |

## Структура проекта

```
.
├── main.py                  # Основной скрипт пайплайна
├── requirements.txt
├── README.md
├── .env.example             # Шаблон переменных окружения
├── .env                     # Твой API key (не коммитить!)
├── .gitignore
├── ТЗ_задание.docx          # Техническое задание (входной файл)
├── чертежи/
│   ├── 01.АС1-С1_...pdf    # Общие архитектурные решения
│   └── 02.АС2-С1_...pdf    # Стеновые и кровельные конструкции
└── comparison_report.md     # Сгенерированный отчёт (результат)
```

## Формат отчёта

```markdown
## Общая информация
## Совпадения ✅
| Параметр | ТЗ | Чертежи |
## Расхождения ⚠️
| Параметр | ТЗ | Чертежи | Критичность | Источник |
## Отсутствует в чертежах ❌
## Выводы
```

## Используемые технологии

- [Anthropic Claude](https://anthropic.com) — LLM с поддержкой Vision
- [PyMuPDF](https://pymupdf.readthedocs.io) — извлечение текста из PDF
- [python-docx](https://python-docx.readthedocs.io) — чтение DOCX
- [Pillow](https://pillow.readthedocs.io) — обработка изображений для Vision
