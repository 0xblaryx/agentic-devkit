# PDF Creation, AcroForm & Visual Verification

Text extraction alone misses clipping, overflow, and font-encoding bugs. Always render affected pages to PNG and inspect them visually.

## Tool selection

| Goal | Primary tool | Fallback |
|---|---|---|
| Extract plain text | `pdfplumber` or `pdftotext -layout` | `pypdf` |
| Extract tables | `pdfplumber` (`extract_tables`) | — |
| Merge, split, rotate, decrypt | `pypdf` | `qpdf` |
| Styled report / HTML layout | Headless browser print-to-PDF (HTML/CSS) | `weasyprint` / `reportlab` |
| Programmatic / absolute layout | `reportlab` (Platypus / Canvas) | `PyMuPDF` (`fitz`) |
| Render pages for visual inspection | `pdftoppm -png -r 150` | `pypdfium2` / `fitz` |
| OCR scanned pages | `pdftoppm` + `pytesseract` | — |
| Fill AcroForms | `pypdf` (`update_page_form_field_values`) | `qpdf` + visual check |

## Creating PDFs & Cyrillic/Unicode safety

- Prefer HTML/CSS + `@page` print styles for human-facing reports and tables (automatic wrapping, clean Cyrillic/Unicode glyphs, predictable pagination).
- **Cyrillic / Unicode / CJK:** never rely on built-in PDF Helvetica/Times for non-ASCII text (renders boxes/tofu). Embed a real TrueType font (`DejaVuSans`, `LiberationSans`, `NotoSans`, or macOS system `.ttf`) when using `reportlab` or `PyMuPDF`. When subsetting OpenType/CFF fonts with `fontTools`, pass `retain_gids=True`.
- Write transformed PDFs to a new output path; keep the source file untouched.

## Filling & validating AcroForms

- Inspect **both** `reader.get_fields()` (`/AcroForm/Fields`) and page `/Annots` (`/Widget` annotations) — appearance streams can render values while the canonical field tree stays stale or orphaned.
- Keep filled forms interactive by default; set `flatten=True` only when the user explicitly requests a static PDF.
- Never flatten or rewrite a digitally signed PDF without explicit user approval.

## Mandatory visual verification

Render affected pages after creating, editing, or filling a PDF:

```bash
pdftoppm -png -r 150 output.pdf /tmp/pdf-check
# Fallback if pdftoppm is absent (PyMuPDF):
# python3 -c "import fitz; [p.get_pixmap(dpi=150).save(f'/tmp/pdf-check-{i+1}.png') for i, p in enumerate(fitz.open('output.pdf'))]"
```

Inspect every affected page image (or representative pages for long documents) for text legibility, Cyrillic/Unicode glyphs, margins, table wrapping, and page breaks before delivering.
