---
name: devkit-office-docs
description: >-
  create, read, edit, validate, or transform office documents (.docx, .xlsx, .xlsm, .csv, .tsv, .pdf)
  while preserving tracked changes, formulas, VBA, Unicode fonts, and visual layout. Use when working
  with Word, Excel, CSV, or PDF inputs or deliverables.
---

# Office Documents (DOCX / XLSX / PDF)

Load **every applicable input and output** format reference before reading, creating, editing, or converting (for example, `XLSM → PDF` loads both spreadsheet and PDF references):

| Format | Reference |
|---|---|
| Word `.docx` (extract, create, OOXML comments/tracked changes) | [`references/docx-integrity.md`](./references/docx-integrity.md) |
| Spreadsheets `.xlsx`, `.xlsm`, `.csv`, `.tsv` (formulas, VBA, recalculation) | [`references/spreadsheet-integrity.md`](./references/spreadsheet-integrity.md) |
| PDF `.pdf` (extract, create, Cyrillic/Unicode fonts, AcroForms, visual check) | [`references/pdf-verification.md`](./references/pdf-verification.md) |

## Shared integrity rules

- **Never overwrite the only copy of a source document** — write to a new output path by default, or keep an untouched backup before an explicitly requested in-place edit.
- **Verify every output natively** before delivering: reopen `.docx`/`.xlsx` programmatically (and inspect packed OOXML when comments/tracked changes are present), recalculate or disclose un-recalculated Excel formulas, and render affected `.pdf` pages to PNG via `pdftoppm` to visually inspect glyphs, wrapping, and page breaks.
- **Disclose limitations honestly:** state what changed, what metadata (tracked changes, comments, macros, signatures, formula caches) was preserved or untouched, and any formatting risk.
