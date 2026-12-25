# DOCX Integrity Rules

A `.docx` is a ZIP archive of OOXML XML parts; keep simple edits simple and handle third-party/legal documents conservatively.

## Decision tree

1. **Read/analyze only:** extract to Markdown/text (`pandoc input.docx -t markdown -o /tmp/input.md`, or fallback `python-docx`). When comments, tracked changes (`<w:ins>` / `<w:del>`), or embedded media may matter, unpack the ZIP read-only (`word/document.xml`, `word/comments.xml`, `word/media/`) and inspect OOXML directly instead of relying on lossy text extraction alone.
2. **Create new prose/structured doc:** generate from Markdown/HTML via `pandoc report.md -o report.docx`, or programmatically via `python-docx`.
3. **Edit your own generated doc:** prefer `python-docx` for owned paragraphs/tables.
4. **Third-party/legal/business doc with tracked changes or comments:** keep an untouched copy, unpack the ZIP (`word/document.xml`, `word/comments.xml`, `word/media/`, `<w:ins>` / `<w:del>`), inspect metadata, and apply the smallest possible OOXML edit. When uncertain, return a proposed patch/summary instead of destroying metadata.

## Verification & hard rules

- Never overwrite the only copy of a user document (write to a new path, or keep an untouched backup before an explicitly requested in-place edit).
- Never silently accept or reject tracked changes (`<w:ins>` / `<w:del>`), drop comments, or flatten formatting unless the user explicitly accepts that tradeoff.
- For documents with comments or tracked changes, inspect OOXML before editing **and** verify the repacked OOXML after packing so revisions/comments are intact.
- Verify after writing by reopening with `python-docx` (`Document('output.docx')`) and, when `pandoc` or LibreOffice is available, converting back to text/PDF for a content and visual sanity check.
- Report input/output paths, exact changes, whether comments/tracked changes were present and preserved, and any formatting risk.
