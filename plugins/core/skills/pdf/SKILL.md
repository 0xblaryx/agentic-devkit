---
name: devkit-pdf
description: >-
  create, read, inspect, fill, or transform PDF files (text/table extraction, merging, splitting, OCR,
  AcroForms, visual layout review). Use when working with .pdf inputs or deliverables; verifies layout
  visually via pdftoppm.
disable-model-invocation: true
---

# PDF Documents

Use this skill when the task involves `.pdf` inputs or deliverables. Always verify visual output by rendering pages to PNG — text extraction alone misses layout, clipping, and font-encoding bugs.

## Tool selection

| Goal | Primary tool | Fallback |
|---|---|---|
| Extract plain text | `pdfplumber` or `pdftotext` | `pypdf` |
| Extract tables | `pdfplumber` (`extract_tables`) | — |
| Merge, split, rotate, decrypt | `pypdf` | `qpdf` |
| Generate styled report / HTML layout | Headless browser print-to-PDF (HTML/CSS) | `weasyprint` / `reportlab` |
| Generate programmatic / absolute layout | `reportlab` (Platypus / Canvas) | `PyMuPDF` (`fitz`) |
| Render pages for visual inspection | `pdftoppm -png -r 150` | `pypdfium2` / `fitz` |
| OCR scanned pages | `pdftoppm` + `pytesseract` | — |
| Fill AcroForms | `pypdf` (`update_page_form_field_values`) | `qpdf` + visual check |

## Reading & extraction

- For text/tables, prefer `pdfplumber` (`page.extract_text()`, `page.extract_tables()`) or `pdftotext -layout`.
- When layout, charts, scans, or visual fidelity matter, render pages with `pdftoppm -png -r 150 input.pdf /tmp/page` and inspect the PNGs directly.

## Creating PDFs

- **Prefer HTML/CSS + print styles** when building human-facing reports or tables (automatic wrapping, clean Cyrillic/Unicode font rendering, predictable pagination via `@page`).
- **Cyrillic / Unicode / CJK safety:** Never rely on built-in PDF Helvetica/Times for non-ASCII text (renders boxes/tofu). Embed a real TrueType font (`DejaVuSans`, `LiberationSans`, `NotoSans`, or macOS system `.ttf`) when using `reportlab` or `PyMuPDF`. When subsetting OpenType/CFF fonts with `fontTools`, pass `retain_gids=True`.
- Keep the original file untouched when transforming an existing PDF; write to a new output path.

## Filling & validating AcroForms

- Inspect **both** `reader.get_fields()` (`/AcroForm/Fields`) and page `/Annots` (`/Widget` annotations) — appearance streams can render values while the canonical field tree stays stale or orphaned.
- Keep filled forms interactive by default. Set `flatten=True` only when the user explicitly asks for a static PDF.
- Never flatten or rewrite a digitally signed PDF without explicit user approval.

## Mandatory visual verification

After creating, editing, or filling a PDF, render affected pages to PNG using `pdftoppm` (or fallback `pypdfium2` / `PyMuPDF` `fitz` when `pdftoppm` is unavailable):

```bash
pdftoppm -png -r 150 output.pdf /tmp/pdf-check
# Fallback if pdftoppm is absent (PyMuPDF):
# python3 -c "import fitz; [p.get_pixmap(dpi=150).save(f'/tmp/pdf-check-{i+1}.png') for i, p in enumerate(fitz.open('output.pdf'))]"
```

Inspect every affected page image (or representative pages for long documents) to confirm text legibility, Cyrillic/Unicode glyphs, margins, table wrapping, and page breaks before delivering the file.
