#!/usr/bin/env python3
"""
Пайплайн сравнения технического задания с рабочей документацией (PDF-чертежами).

Шаги:
1. DOCX (ТЗ)   → Markdown
2. PDF-чертежи → Markdown (текст через PyMuPDF + Vision для ключевых страниц)
3. LLM-сравнение ТЗ vs чертежи
4. Сохранение comparison_report.md
"""

from __future__ import annotations

import argparse
import base64
import io
import os
import sys
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF
import anthropic
from docx import Document
from dotenv import load_dotenv
from PIL import Image

load_dotenv()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _page_to_jpeg_b64(page: fitz.Page, dpi: int = 150) -> str:
    """Render a PDF page to a JPEG base64 string (max 4000px on longest side)."""
    mat = fitz.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    # Anthropic Vision limit: 8000px per side; stay well within it
    max_side = 4000
    if max(img.width, img.height) > max_side:
        scale = max_side / max(img.width, img.height)
        img = img.resize(
            (int(img.width * scale), int(img.height * scale)),
            Image.LANCZOS,
        )
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.standard_b64encode(buf.getvalue()).decode()


def _is_spec_page(text: str) -> bool:
    """Return True if the page looks like a specification / data sheet worth Vision-analysing."""
    keywords = [
        "спецификация", "ведомость", "общие данные", "общие указания",
        "кровля", "утеплитель", "мембрана", "сэндвич", "панель",
        "ворота", "окна", "RAL", "толщин", "уклон", "отметка",
        "параметр", "нагрузк", "снег", "ветер",
    ]
    low = text.lower()
    return any(kw.lower() in low for kw in keywords)


# ---------------------------------------------------------------------------
# Step 1 – DOCX → Markdown
# ---------------------------------------------------------------------------

def docx_to_markdown(docx_path: str) -> str:
    """Convert a DOCX file to plain Markdown string."""
    doc = Document(docx_path)
    lines: list[str] = []

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            lines.append("")
            continue
        style = para.style.name.lower()
        if "heading 1" in style:
            lines.append(f"# {text}")
        elif "heading 2" in style:
            lines.append(f"## {text}")
        elif "heading 3" in style:
            lines.append(f"### {text}")
        elif "list" in style or text.startswith(("•", "-", "*")):
            lines.append(f"- {text.lstrip('•- *')}")
        else:
            lines.append(text)

    for table in doc.tables:
        lines.append("")
        for i, row in enumerate(table.rows):
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            lines.append("| " + " | ".join(cells) + " |")
            if i == 0:
                lines.append("| " + " | ".join(["---"] * len(cells)) + " |")
        lines.append("")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Step 2 – PDF → Markdown (hybrid: text + selective Vision)
# ---------------------------------------------------------------------------

def _extract_page_text(page: fitz.Page) -> str:
    """Extract text blocks from a page, preserving rough layout."""
    blocks = page.get_text("blocks")
    # blocks: (x0, y0, x1, y1, text, block_no, block_type)
    # Sort top-to-bottom, left-to-right
    blocks = sorted(blocks, key=lambda b: (round(b[1] / 30), b[0]))
    lines = [b[4].strip() for b in blocks if b[6] == 0 and b[4].strip()]
    return "\n".join(lines)


def _vision_extract_page(
    page: fitz.Page,
    client: anthropic.Anthropic,
    model: str,
    page_num: int,
) -> str:
    """Use Claude Vision to extract structured data from a page image."""
    img_b64 = _page_to_jpeg_b64(page, dpi=150)
    response = client.messages.create(
        model=model,
        max_tokens=2048,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": "image/jpeg",
                            "data": img_b64,
                        },
                    },
                    {
                        "type": "text",
                        "text": (
                            "Это страница строительного чертежа/спецификации. "
                            "Извлеки ВСЕ числовые параметры, марки, обозначения и таблицы "
                            "в виде структурированного Markdown. "
                            "Укажи: размеры, отметки, RAL-коды, марки материалов, "
                            "толщины, уклоны, нагрузки, типы конструкций. "
                            "Таблицы оформляй в Markdown-формате. "
                            "Выводи только данные, без пояснений."
                        ),
                    },
                ],
            }
        ],
    )
    return response.content[0].text


def extract_pdf_content(
    pdf_path: str,
    client: anthropic.Anthropic,
    vision_model: str,
    use_vision: bool = True,
) -> str:
    """
    Extract all content from a PDF.
    Text extraction via PyMuPDF for all pages;
    Vision API additionally for pages identified as specification sheets.
    """
    doc = fitz.open(pdf_path)
    pdf_name = Path(pdf_path).name
    sections: list[str] = [f"# Документ: {pdf_name}\n"]

    for i, page in enumerate(doc):
        page_num = i + 1
        raw_text = _extract_page_text(page)
        char_count = len(raw_text)

        section_lines = [f"## Страница {page_num} ({char_count} симв.)"]

        if raw_text.strip():
            section_lines.append("\n### Извлечённый текст\n")
            section_lines.append(raw_text)

        # Additionally apply Vision for spec/data pages
        if use_vision and char_count >= 400 and _is_spec_page(raw_text):
            print(f"    [Vision] {pdf_name} стр.{page_num} ({char_count} симв.)")
            vision_text = _vision_extract_page(page, client, vision_model, page_num)
            section_lines.append("\n### Vision-анализ (структурированные данные)\n")
            section_lines.append(vision_text)

        sections.append("\n".join(section_lines))

    doc.close()
    return "\n\n---\n\n".join(sections)


# ---------------------------------------------------------------------------
# Step 3 – LLM comparison
# ---------------------------------------------------------------------------

COMPARISON_PROMPT = """\
Ты — эксперт-технический аудитор строительной документации.

Тебе предоставлены:
1. **Техническое задание (ТЗ)** — требования заказчика
2. **Рабочая документация** — два комплекта PDF-чертежей

Твоя задача: детально сравнить требования ТЗ с данными чертежей.

---

# ТЕХНИЧЕСКОЕ ЗАДАНИЕ

{tz}

---

# РАБОЧАЯ ДОКУМЕНТАЦИЯ

{drawings}

---

# ФОРМАТ ОТЧЁТА

Составь отчёт строго по этой структуре:

## Общая информация

- Объект анализа
- Перечень проанализированных документов (количество чертежей, страниц)
- Краткое описание объекта

## Совпадения ✅

| Параметр | ТЗ | Чертежи |
|----------|-----|---------|

(только подтверждённые совпадения с конкретными значениями из обоих источников)

## Расхождения ⚠️

| Параметр | ТЗ | Чертежи | Критичность | Источник в чертежах |
|----------|-----|---------|-------------|---------------------|

Уровни критичности:
- **КРИТИЧНО** — влияет на безопасность, несущую способность, соответствие нормам
- **ВАЖНО** — влияет на функциональность, стоимость, энергоэффективность
- **НЕЗНАЧИТЕЛЬНО** — эстетика, незначительные отличия

## Отсутствует в чертежах ❌

Перечисли требования ТЗ, для которых не найдено подтверждения в чертежах. Для каждого пункта поясни, почему это важно.

## Выводы

- **Итого**: X совпадений, Y расхождений (из них Z критичных), W отсутствующих параметров
- **Ключевые проблемы**: краткое описание наиболее критичных расхождений
- **Рекомендации**: конкретные действия для устранения расхождений

---

ВАЖНО:
- Указывай только реальные расхождения с конкретными цифрами/значениями из обоих документов
- Не придумывай расхождения там, где их нет
- Если значение есть только в ТЗ или только в чертежах — помести в "Отсутствует в чертежах"
- Ссылайся на конкретные листы/страницы чертежей где это возможно
"""


def compare_tz_with_drawings(
    tz_markdown: str,
    drawings: dict[str, str],
    client: anthropic.Anthropic,
    model: str,
) -> str:
    """Send TZ + drawings content to LLM and get a structured comparison report."""
    drawings_text = ""
    for name, content in drawings.items():
        drawings_text += f"\n\n---\n\n## Комплект: {name}\n\n{content}"

    prompt = COMPARISON_PROMPT.format(tz=tz_markdown, drawings=drawings_text)

    # Truncate if too long (keep within ~180k tokens)
    max_chars = 700_000
    if len(prompt) > max_chars:
        print(f"  [!] Текст слишком длинный ({len(prompt):,} симв.), обрезаем до {max_chars:,}")
        prompt = prompt[:max_chars] + "\n\n[...документ обрезан из-за ограничений размера...]"

    response = client.messages.create(
        model=model,
        max_tokens=8192,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Сравнение ТЗ с PDF-чертежами через LLM",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--tz",
        default="ТЗ_задание.docx",
        help="Путь к DOCX-файлу технического задания (default: ТЗ_задание.docx)",
    )
    parser.add_argument(
        "--drawings",
        default="чертежи",
        help="Папка с PDF-чертежами (default: чертежи)",
    )
    parser.add_argument(
        "--output",
        default="comparison_report.md",
        help="Имя выходного файла (default: comparison_report.md)",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="Anthropic API key (или задайте ANTHROPIC_API_KEY)",
    )
    parser.add_argument(
        "--extraction-model",
        default="claude-sonnet-4-6",
        help="Модель для Vision-извлечения данных (default: claude-sonnet-4-6)",
    )
    parser.add_argument(
        "--comparison-model",
        default="claude-opus-4-6",
        help="Модель для итогового сравнения (default: claude-opus-4-6)",
    )
    parser.add_argument(
        "--no-vision",
        action="store_true",
        help="Отключить Vision API (только текстовое извлечение через PyMuPDF)",
    )
    parser.add_argument(
        "--save-intermediate",
        action="store_true",
        help="Сохранять промежуточные Markdown-файлы (tz_extracted.md, *_extracted.md)",
    )
    args = parser.parse_args()

    # --- API key ---
    api_key = args.api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print(
            "Ошибка: необходим Anthropic API key.\n"
            "  Используйте: --api-key <key>\n"
            "  или задайте переменную окружения: export ANTHROPIC_API_KEY=<key>",
            file=sys.stderr,
        )
        sys.exit(1)

    client = anthropic.Anthropic(api_key=api_key)
    use_vision = not args.no_vision

    # --- Step 1: TZ DOCX → Markdown ---
    tz_path = Path(args.tz)
    if not tz_path.exists():
        print(f"Ошибка: файл ТЗ не найден: {tz_path}", file=sys.stderr)
        sys.exit(1)

    print(f"[1/4] Конвертация ТЗ: {tz_path}")
    tz_markdown = docx_to_markdown(str(tz_path))
    print(f"  → Извлечено {len(tz_markdown):,} символов")

    if args.save_intermediate:
        out = Path("tz_extracted.md")
        out.write_text(tz_markdown, encoding="utf-8")
        print(f"  → Сохранено в {out}")

    # --- Step 2: PDFs → Markdown ---
    drawings_dir = Path(args.drawings)
    if not drawings_dir.is_dir():
        print(f"Ошибка: папка с чертежами не найдена: {drawings_dir}", file=sys.stderr)
        sys.exit(1)

    pdf_files = sorted(drawings_dir.glob("*.pdf"))
    if not pdf_files:
        print(f"Ошибка: PDF-файлы не найдены в {drawings_dir}", file=sys.stderr)
        sys.exit(1)

    print(f"\n[2/4] Извлечение данных из {len(pdf_files)} PDF-файлов"
          + (" (Vision включён)" if use_vision else " (только текст)"))

    drawings: dict[str, str] = {}
    for pdf_path in pdf_files:
        print(f"  Обрабатываем: {pdf_path.name}")
        content = extract_pdf_content(
            str(pdf_path),
            client,
            vision_model=args.extraction_model,
            use_vision=use_vision,
        )
        drawings[pdf_path.stem] = content
        print(f"    → Извлечено {len(content):,} символов")

        if args.save_intermediate:
            safe = pdf_path.stem.replace(" ", "_")
            out = Path(f"{safe}_extracted.md")
            out.write_text(content, encoding="utf-8")
            print(f"    → Сохранено в {out}")

    # --- Step 3: LLM comparison ---
    print(f"\n[3/4] Сравнение через LLM ({args.comparison_model})...")
    report = compare_tz_with_drawings(tz_markdown, drawings, client, args.comparison_model)

    # --- Step 4: Save report ---
    out_path = Path(args.output)
    out_path.write_text(report, encoding="utf-8")
    print(f"\n[4/4] Отчёт сохранён: {out_path}  ({len(report):,} символов)")
    print("\nГотово!")


if __name__ == "__main__":
    main()
