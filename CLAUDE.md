# Bookfinder General

Research library and catalog search. Named after the Witchfinder General.

## Tech Stack
- Python 3.11+ | Package: `bookfinder_general/`
- `playwright` • browser automation (legacy search)
- `pymupdf4llm` • PDF-to-Markdown extraction
- `deep-translator` • auto-translation (Google Translate)
- `fpdf2` • PDF report generation
- `mcp` SDK • MCP server (11 tools)
- `flask` • web UI
- `rich` • CLI
- stop-slop rules embedded in summarizer

## Project Structure
```
bookfinder_general/
  mcp_server.py      # MCP server (11 tools)
  search.py          # Source selection and legacy search
  catalogs.py        # Open Library and Crossref records
  zlibrary.py        # Optional heartleo/zlib JSON client
  intake.py          # PDF/EPUB validation and deduplication
  browser.py         # Playwright automation
  download.py        # Download with mirror fallback
  extractor.py       # PDF/EPUB to Markdown
  translator.py      # Auto-translation
  library.py         # Research library management
  summarizer.py      # Summary generation + stop-slop
  pdf_generator.py   # Markdown to PDF
  cli.py             # CLI interface
  config.py          # Configuration
templates/index.html # Web UI
app.py               # Flask server
main.py              # CLI entry
START.bat            # Windows launcher
```

## MCP Tools (11)
search_books, download_book, import_book, list_library, read_book, search_book_content,
summarize_book, summarize_topic, save_book_summary, save_research_brief,
prepare_book_for_skill

## Research sources
Check the local library first. Open Library and Crossref return catalog records.
For file results pass source and source_id unchanged. Z-Library uses a separately
authenticated client. Do not ask for login details or cookies. Import selected PDFs
and EPUBs with import_book. Large PDFs use embedded text before optional OCR.

## Running
- Web: `python app.py` or `START.bat` → http://localhost:5000
- MCP: `python -m bookfinder_general.mcp_server`
- CLI: `python main.py`

## Configuration
See README.md for BOOKFINDER_SOURCE, BOOKFINDER_ZLIB_BIN, legacy ANNAS_KEY,
BOOKFINDER_LIBRARY and BOOKFINDER_SYNC.

## CRITICAL RULES • Read Before Editing

### Never print to stdout
The MCP server uses stdout for JSON-RPC. **Any `print()` without `file=sys.stderr` will corrupt the transport and hang the client.** This caused hours of debugging on 2026-03-22. Every print statement in the entire codebase MUST use `file=sys.stderr`. No exceptions.

### Playwright must stay on its dedicated thread
All Playwright calls go through `_pw_executor` (a single-thread ThreadPoolExecutor) in `browser.py`. Never call Playwright directly from `asyncio.to_thread()` • greenlets are tied to the thread that created them and will crash with "Cannot switch to a different thread."

### Don't use MCP Context for progress
`ctx.report_progress()` can hang if the client doesn't support it. We removed Context entirely. Log progress to stderr with `logger.info()` instead.

### Keep extraction under control
- PDFs >25MB skip text extraction (likely scanned/image PDFs that hang pymupdf4llm)
- EPUBs are exempt from size limits (images inflate the zip but text is always small)
- EPUB extractor must match `.xml` content files, not just `.xhtml/.html/.htm`
- All async steps need `asyncio.wait_for()` timeouts
- Every code path in MCP tools must return JSON, never raise unhandled exceptions

### Search results need title relevance ranking
Anna's Archive returns results ranked by its own algorithm, which often matches on author name or random words instead of the actual title. `search.py` re-ranks results using `_rank_by_relevance()` which scores by query-word overlap in the title. Without this, searching "Supplying War Van Creveld" returns a random Patton book, and "Guns of August Tuchman" returns a Chinese translation. Do not remove the re-ranking step.

### Dependencies
- Playwright is optional • guarded by `PLAYWRIGHT_AVAILABLE` flag in `browser.py`
- All versions pinned in `requirements.txt` and `pyproject.toml`
- Don't add loose version ranges (`>=`) • pin exact versions (`==`)

### Library and git sync
- Library lives at `~/Research/BookFinder/` (configurable via `BOOKFINDER_LIBRARY`)
- Keep research libraries separate from the public source tree.
- Check that the library’s ignore rules exclude `**/original.*` before enabling sync.
- `BOOKFINDER_SYNC=true` enables git sync after MCP downloads
