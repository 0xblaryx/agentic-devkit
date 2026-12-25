# Spreadsheet Integrity Rules (XLSX / XLSM / CSV / TSV)

Keep spreadsheet workflows verifiable and loss-aware.

## Decision tree

1. **CSV/TSV or simple analysis:** use Python `csv`/`pandas` when available.
2. **Read `.xlsx` values vs formulas:** use `openpyxl` with `data_only=True` for cached formula results and `data_only=False` to inspect formulas.
3. **Create a new workbook:** use `openpyxl`; keep formulas simple and documented.
4. **Edit an existing workbook:** inspect sheets, dimensions, formulas, merged ranges, filters, tables, and named ranges first; preserve structure, styles, hidden sheets, and macros unless the user explicitly wants a rebuild.
5. **Macro-enabled `.xlsm`:** load with `keep_vba=True` when editing so VBA macros are never silently dropped.

## Formula validation & recalculation honesty

- When adding or editing formulas, verify cell references and fill-down ranges. For any user-facing workbook edit (including input-only value changes that feed existing formulas), check for formula errors: `#REF!`, `#DIV/0!`, `#VALUE!`, `#N/A`, `#NAME?`.
- `openpyxl` writes formula strings without computing cached values. Recalculate via LibreOffice headless (`soffice --headless --convert-to xlsx --outdir /tmp/recalc output.xlsx`) when available; otherwise verify the workbook opens cleanly and **explicitly disclose** that formula cached values are not recalculated until opened in Excel/LibreOffice.

## Hard rules

- Never overwrite a source workbook without explicit instruction (keep an untouched backup even before an explicitly requested in-place edit).
- Never claim formula results were recalculated unless recalculated through a compatible engine.
- Never silently drop hidden sheets, macros, or template formatting.
- Report files read/written, sheets and formulas changed, validation performed, and any recalculation/formatting limits.
