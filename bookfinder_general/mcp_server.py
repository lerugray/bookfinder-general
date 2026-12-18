"""BookFinder MCP Server.

Provides AI assistants with tools to search, download, and read research books.
Connect this server to Claude Code, Cursor, or any MCP-compatible AI tool.
"""

import asyncio
import json
import logging
import os
from pathlib import Path
import re
import sys

from mcp.server.fastmcp import FastMCP

logger = logging.getLogger("bookfinder-general")
logging.basicConfig(
    level=logging.INFO,
    format="[bookfinder %(asctime)s] %(message)s",
    datefmt="%H:%M:%S",
    stream=sys.stderr,
)

from .config import LIBRARY_DIR
from .intake import import_file, origin
from .zlibrary import fetch
from .library import (
    BookEntry,
    get_book,
    get_book_content,
    list_books,
    save_book,
    search_library,
)

mcp = FastMCP(
    "bookfinder-general",
    instructions=(
        "Bookfinder General helps you search for, download, and read research books. "
        "Use search_books. Open Library and Crossref return records with links only. "
        "For file results pass the result's source and source_id to download_book, "
        "or use import_book on a local PDF or EPUB that the user selects. "
        "Never request account details. Use download_book to "
        "save them with extracted text and translations, read_book to analyze content, "
        "and summarize_book to create clean research summaries with PDF reports. "
        "IMPORTANT: Always prefer EPUB format over PDF when both are available — "
        "EPUBs often contain searchable text, while large PDFs may need OCR."
    ),
)


def _validate_deps():
    """Check optional dependencies at startup and log warnings."""
    from .config import AA_KEY
    from .browser import PLAYWRIGHT_AVAILABLE

    if not PLAYWRIGHT_AVAILABLE:
        logger.warning("Playwright not installed — Anna’s Archive browser search disabled")
    if not AA_KEY and not PLAYWRIGHT_AVAILABLE:
        logger.info("Local import and the optional Z-Library client work independently of Anna’s Archive.")
    if AA_KEY:
        logger.info(f"ANNAS_KEY configured — fast downloads enabled")

    # PyMuPDF's layout parser otherwise writes notices into the JSON-RPC stream.
    try:
        import pymupdf
        pymupdf.set_messages(stream=sys.stderr)
    except ImportError:
        logger.warning("PyMuPDF not installed — PDF intake disabled")

    for mod, name in [("pymupdf4llm", "PDF text extraction"), ("deep_translator", "translation")]:
        try:
            __import__(mod)
        except ImportError:
            logger.warning(f"{mod} not installed — {name} disabled")

    try:
        __import__("rapidocr")
    except ImportError:
        try:
            __import__("rapidocr_onnxruntime")
        except ImportError:
            logger.warning("rapidocr not installed — OCR for scanned PDFs disabled")


def _sync_library(entry):
    """Auto-commit and push library changes to git (if BOOKFINDER_SYNC is enabled)."""
    import subprocess
    from .config import LIBRARY_SYNC, LIBRARY_DIR

    if not LIBRARY_SYNC:
        return

    git_dir = os.path.join(LIBRARY_DIR, ".git")
    if not os.path.isdir(git_dir):
        logger.warning("BOOKFINDER_SYNC enabled but library is not a git repo")
        return

    try:
        run = lambda cmd: subprocess.run(
            cmd, cwd=LIBRARY_DIR, capture_output=True, text=True, timeout=10
        )

        # Stage the book's directory
        run(["git", "add", f"{entry.id}/"])

        # Commit
        msg = f"Add: {entry.title}"
        if entry.author:
            msg += f" by {entry.author}"
        result = run(["git", "commit", "-m", msg])
        if result.returncode != 0:
            if "nothing to commit" in result.stdout:
                return
            logger.warning(f"Library git commit failed: {result.stderr.strip()}")
            return

        # Push (best-effort)
        result = run(["git", "push"])
        if result.returncode == 0:
            logger.info(f"Library synced: {entry.id}")
        else:
            logger.warning(f"Library push failed (committed locally): {result.stderr.strip()}")

    except Exception as e:
        logger.warning(f"Library sync error: {e}")


@mcp.tool()
async def search_books(
    query: str,
    language: str = "",
    file_format: str = "",
    content_type: str = "",
    source: str = "",
    page: int = 1,
) -> str:
    """Search one catalog. Pass source and source_id unchanged to download_book.

    Results are sorted with EPUB first (best for text extraction), then PDF.
    When downloading, prefer the first EPUB result with a real file size —
    Some large PDFs are scanned images and require OCR.

    Args:
        query: Search terms — works with titles in any language, author names,
               ISBN, or topic descriptions.
        language: Filter by language code (e.g. 'en', 'de', 'fr'). Empty for all.
        file_format: Filter by file type (e.g. 'pdf', 'epub'). Empty for all.
                     Leave empty to get both formats (recommended).
        source: openlibrary (book records), crossref (journal articles), zlibrary or annas.
                Omit filters for record searches. Records have URLs, no files.
                An empty value uses the configured catalog.
        page: Page number starting at 1.
        content_type: Anna's Archive only. Filter by content type ('book_nonfiction', 'book_fiction',
                      'magazine', etc.). Empty for all.

    Returns:
        JSON array of search results with title, author, year, format, size, source and source_id.
    """
    from .search import default_source, search

    def _do_search():
        return search(
            query=query,
            lang=language,
            ext=file_format,
            content=content_type, source=source or default_source(), page=page,
        )

    try:
        results, mirror = await asyncio.wait_for(asyncio.to_thread(_do_search), timeout=120)
    except asyncio.TimeoutError:
        return json.dumps({"error": "Search timed out after 2 minutes. Try again."})
    except (ConnectionError, ValueError) as e:
        return json.dumps({"error": str(e)})
    except Exception as e:
        logger.error(f"Search error: {e}")
        return json.dumps({"error": f"Search failed: {e}"})

    if not results:
        return json.dumps({"results": [], "message": "No results found.", "suggestion": "Try broader search terms, search by author name, or try a different language."})

    # Sort results: EPUB first (better text extraction), then by file size descending
    # Filter out stub files (under 1KB) that are just metadata
    def _sort_key(r):
        size_str = r.filesize or "0"
        try:
            if "MB" in size_str:
                size_val = float(size_str.replace("MB", "").strip())
            elif "KB" in size_str:
                size_val = float(size_str.replace("KB", "").strip()) / 1024
            else:
                size_val = 0
        except ValueError:
            size_val = 0
        # EPUB gets priority (0), then PDF (1), then others (2)
        fmt_priority = 0 if r.extension == "epub" else (1 if r.extension == "pdf" else 2)
        # Within same format, prefer larger files (more likely to be real)
        return (fmt_priority, 0 if r.source == "zlibrary" else -size_val)

    sorted_results = sorted(results, key=_sort_key)

    return json.dumps({
        "results": [
            {
                "title": r.title,
                "author": r.author,
                "year": r.year,
                "language": r.language,
                "format": r.extension,
                "size": r.filesize,
                "publisher": r.publisher, "record_url": r.url if r.source in {"openlibrary", "crossref"} else "",
                "source": r.source, "source_id": r.source_id or r.md5,
                "md5": r.md5,
            }
            for r in sorted_results
        ],
        "count": len(sorted_results),
        "mirror": mirror,
        "note": ("Records only. Open record_url for access options or import a local file."
                 if mirror in {"openlibrary", "crossref"} else "EPUB files first, then PDFs."),
    }, ensure_ascii=False)


@mcp.tool()
async def download_book(
    md5: str = "",
    title: str = "",
    author: str = "",
    year: str = "",
    language: str = "",
    file_format: str = "pdf",
    save_to_project: bool = False,
    project_path: str = "",
    translate: bool = True,
    source: str = "",
    source_id: str = "",
) -> str:
    """Download a book and process it for research use.

    Downloads the book, extracts text to readable markdown, and translates
    non-English books to English. The processed book is saved to the
    research library.

    Args:
        source: zlibrary or annas, as returned by search_books.
        source_id: Full edition reference from search_books. Required for Z-Library.
        md5: Legacy Anna's Archive file ID. Leave empty for Z-Library.
        title: Book title (for organizing the library).
        author: Book author.
        year: Publication year.
        language: Book language (triggers translation if not English).
        file_format: File format from search results (e.g. 'pdf', 'epub', 'azw3').
        save_to_project: If True, also saves a copy to the current project's
                         research/ folder.
        project_path: Path to the project directory (used with save_to_project).
        translate: Whether to auto-translate non-English books to English.

    Returns:
        JSON with the book's library ID and paths to all generated files.
    """
    try:
        if source in {"openlibrary", "crossref"}:
            raise ValueError("This is a catalog record. Open record_url or use import_book for a local copy.")
        if source == "zlibrary" or (not source and ":" in source_id):
            if md5 or file_format.lower() not in {"pdf", "epub", ""}:
                raise ValueError("Use a Z-Library source_id and a PDF or EPUB result without an MD5.")
            project = Path(project_path).expanduser() if save_to_project and project_path else None
            saved = await asyncio.to_thread(
                fetch, source_id, title=title, author=author, year=year, language=language,
                project_dir=project, translate=translate,
            )
            if project:
                saved["project_path"] = str(project / "research" / saved["book_id"])
            if saved["status"] == "downloaded":
                entry = get_book(saved["book_id"])
                if entry:
                    await asyncio.to_thread(_sync_library, entry)
            return json.dumps(saved, ensure_ascii=False)
        if source not in {"", "annas"} or (md5 and source_id and md5 != source_id):
            raise ValueError("Use the matching source and source_id from one search result.")
        md5 = md5 or source_id
        if not re.fullmatch(r"[0-9a-fA-F]{32}", md5):
            raise ValueError("Supply a valid MD5 or the source and source_id from search_books.")
        return await _download_book_impl(
            md5=md5, title=title, author=author, year=year,
            language=language, file_format=file_format,
            save_to_project=save_to_project,
            project_path=project_path, translate=translate,
        )
    except (ConnectionError, ValueError) as e:
        return json.dumps({"error": str(e)})
    except Exception as e:
        logger.error(f"download_book crashed: {e}")
        return json.dumps({"error": f"Download failed unexpectedly: {e}"})


async def _download_book_impl(
    md5: str, title: str, author: str, year: str,
    language: str, file_format: str, save_to_project: bool,
    project_path: str, translate: bool,
) -> str:
    from .download import try_download_from_links
    from .search import get_download_links

    display_title = title or md5[:12]

    # Step 1: Check if already downloaded
    logger.info(f"Step 1/4: Checking library for '{display_title}'...")
    existing = [b for b in list_books() if b.md5 == md5]
    if existing:
        book = existing[0]
        logger.info(f"Already in library: {book.id}")
        result = {
            "status": "already_downloaded",
            "book_id": book.id,
            "title": book.title,
            "has_content": book.has_content,
            "has_translation": book.has_translation,
            "library_path": book.dir_path,
        }
        if save_to_project and project_path:
            from .library import _copy_to_project
            _copy_to_project(book, project_path)
            result["project_path"] = os.path.join(project_path, "research", book.id)
        return json.dumps(result)

    # Step 2: Get download links
    logger.info(f"Step 2/4: Finding download links for '{display_title}'...")

    def _get_links():
        return get_download_links(md5)

    try:
        links = await asyncio.wait_for(asyncio.to_thread(_get_links), timeout=120)
    except asyncio.TimeoutError:
        logger.error("Timed out getting download links (120s)")
        return json.dumps({"error": "Timed out finding download links. Try again."})
    except Exception as e:
        logger.error(f"Failed to get links: {e}")
        return json.dumps({"error": f"Could not get download links: {e}"})

    if not links:
        logger.error("No download links found")
        return json.dumps({"error": "No download links found for this book.", "suggestion": "Try searching for a different edition or format (epub instead of pdf)."})

    logger.info(f"Found {len(links)} download link(s): {', '.join(l['source'] for l in links)}")

    # Step 3: Download the file
    logger.info(f"Step 3/4: Downloading '{display_title}' ({len(links)} source(s))...")
    ext = file_format or "pdf"
    import tempfile
    temp_dir = tempfile.mkdtemp(prefix="bookfinder_")

    def _do_download():
        return try_download_from_links(
            links=links,
            title=title or md5,
            extension=ext,
            download_dir=temp_dir,
        )

    try:
        filepath = await asyncio.wait_for(asyncio.to_thread(_do_download), timeout=180)
    except asyncio.TimeoutError:
        logger.error("Download timed out (180s)")
        return json.dumps({"error": "Download timed out after 3 minutes."})
    except Exception as e:
        logger.error(f"Download error: {e}")
        return json.dumps({"error": f"Download failed: {e}"})

    if not filepath:
        logger.error("Download failed — all sources unavailable")
        return json.dumps({"error": "Download failed — all mirror sources were unavailable.", "suggestion": "Try a different format or search for another edition of this book."})

    file_size_mb = os.path.getsize(filepath) / (1024 * 1024)
    logger.info(f"Downloaded {file_size_mb:.1f}MB to temp")

    # Detect actual extension from downloaded file
    actual_ext = os.path.splitext(filepath)[1].lstrip(".").lower()
    if actual_ext:
        ext = actual_ext

    # Step 4: Save to library with text extraction
    logger.info(f"Step 4/4: Saving and extracting text for '{display_title}'...")

    def _do_save():
        return save_book(
            filepath=filepath,
            title=title or "Unknown",
            author=author,
            year=year,
            language=language,
            extension=ext,
            filesize="",
            md5=md5,
            source_url=f"annas-archive/md5/{md5}",
            extract_text=True,
            translate=translate and bool(language) and language.lower() not in ("english", "en"),
            project_dir=project_path if save_to_project else None,
        )

    try:
        entry = await asyncio.wait_for(asyncio.to_thread(_do_save), timeout=300)
    except asyncio.TimeoutError:
        logger.error("Save/extraction timed out (300s)")
        return json.dumps({"error": "Text extraction timed out. Book was downloaded but processing failed."})
    except Exception as e:
        logger.error(f"Failed to save: {e}")
        return json.dumps({"error": f"Failed to save book: {e}"})

    # Clean up temp file
    try:
        os.remove(filepath)
        os.rmdir(temp_dir)
    except Exception:
        pass

    logger.info(f"Done! Book saved as '{entry.id}'")

    # Auto-sync library to git if enabled
    _sync_library(entry)

    result = {
        "status": "downloaded",
        "book_id": entry.id,
        "title": entry.title,
        "library_path": entry.dir_path,
        "has_content": entry.has_content,
        "has_translation": entry.has_translation,
        "files": {
            "original": entry.original_file,
            "content": "content.md" if entry.has_content else None,
            "translation": "content_en.md" if entry.has_translation else None,
        },
    }
    if save_to_project and project_path:
        result["project_path"] = os.path.join(project_path, "research", entry.id)

    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
async def import_book(filepath: str, title: str = "", author: str = "", year: str = "",
                      language: str = "", source: str = "local", translate: bool = False) -> str:
    """Import a user-selected local PDF or EPUB, including articles. No catalog login required.

    Set source to zlibrary for a file saved from that website, otherwise local.
    Uses embedded metadata where available. Translation is optional and sends text
    to the configured translation service. Local imports do not trigger git sync.
    """
    try:
        saved = await asyncio.to_thread(
            import_file, Path(filepath).expanduser(), title=title, author=author, year=year,
            language=language, source=source, translate=translate,
        )
        return json.dumps(saved, ensure_ascii=False)
    except ValueError as exc:
        return json.dumps({"error": str(exc)})
    except OSError:
        return json.dumps({"error": "Could not read the selected file or write the library."})


@mcp.tool()
def list_library(query: str = "") -> str:
    """List books in the research library.

    Args:
        query: Optional search filter — matches against title, author, and tags.
               Leave empty to list all books.

    Returns:
        JSON array of books in the library with metadata.
    """
    books = list_books(query)

    if not books:
        if query:
            return json.dumps({"books": [], "message": f"No books matching '{query}' in library."})
        return json.dumps({"books": [], "message": "Library is empty. Use search_books and download_book to add books."})

    return json.dumps({
        "books": [
            {
                "id": b.id, "source": origin(b),
                "title": b.title,
                "author": b.author,
                "year": b.year,
                "language": b.language,
                "format": b.extension,
                "has_content": b.has_content,
                "has_translation": b.has_translation,
            }
            for b in books
        ],
        "count": len(books),
        "library_path": LIBRARY_DIR,
    }, ensure_ascii=False)


@mcp.tool()
def read_book(
    book_id: str,
    translated: bool = True,
    max_chars: int = 50000,
) -> str:
    """Read the extracted text content of a book from the library.

    Returns the book's content as markdown text, ready for analysis.
    For non-English books, returns the English translation by default.

    Args:
        book_id: The book's library ID (from list_library or download_book).
        translated: If True, prefer the English translation when available.
        max_chars: Maximum characters to return (0 = unlimited).
                   Default 50000 (~12k tokens). Use 0 for full text.

    Returns:
        The book's content as markdown text.
    """
    book = get_book(book_id)
    if not book:
        return json.dumps({"error": f"Book '{book_id}' not found in library."})

    content = get_book_content(book_id, translated=translated, max_chars=max_chars)
    if not content:
        return json.dumps({
            "error": "No extracted text available for this book.",
            "hint": "The book may not have been processed yet, or text extraction may have failed.",
        })

    return content


@mcp.tool()
def search_book_content(query: str, max_results: int = 10) -> str:
    """Full-text search across all books in the research library.

    Searches through the extracted text of all downloaded books and returns
    matching excerpts with context. Useful for finding specific information
    across your research materials.

    Args:
        query: Text to search for across all books.
        max_results: Maximum number of books to return matches from.

    Returns:
        JSON with matching books and relevant text excerpts.
    """
    results = search_library(query, max_results=max_results)

    if not results:
        return json.dumps({
            "results": [],
            "message": f"No matches for '{query}' across library books.",
        })

    return json.dumps({
        "results": results,
        "count": len(results),
        "query": query,
    }, ensure_ascii=False)


@mcp.tool()
def summarize_book(
    book_id: str,
    focus: str = "",
) -> str:
    """Get instructions and content for summarizing a book.

    Returns the book's content along with instructions for writing a clean,
    detailed research summary. After you generate the summary, call
    save_book_summary to save it as Markdown and PDF.

    The instructions include stop-slop rules to ensure the summary reads
    like natural, human-written prose — not AI-generated text.

    Args:
        book_id: The book's library ID.
        focus: Optional focus area (e.g. "artillery tactics",
               "economic impacts"). Leave empty for a general summary.

    Returns:
        A prompt with the book content and summary instructions.
        Generate the summary from this, then call save_book_summary.
    """
    from .summarizer import get_summary_prompt

    result = get_summary_prompt(book_id, focus=focus)

    if "error" in result:
        return json.dumps(result)

    return result["prompt"]


@mcp.tool()
def summarize_topic(
    topic: str,
    book_ids: list[str],
    focus: str = "",
) -> str:
    """Get instructions for synthesizing multiple books into a topic summary.

    Combines content from multiple books and provides instructions for
    writing a unified research brief. After generating the summary,
    call save_topic_summary to save it.

    Args:
        topic: The research topic (e.g. "Napoleonic cavalry tactics").
        book_ids: List of book IDs to synthesize.
        focus: Optional specific focus within the topic.

    Returns:
        A prompt with combined book content and synthesis instructions.
    """
    from .summarizer import get_topic_summary_prompt

    result = get_topic_summary_prompt(book_ids, topic, focus=focus)

    if "error" in result:
        return json.dumps(result)

    return result["prompt"]


@mcp.tool()
def save_book_summary(
    book_id: str,
    summary_text: str,
    generate_pdf: bool = True,
) -> str:
    """Save a generated summary for a book.

    Saves the summary as Markdown and generates a polished PDF
    with a professional cover page and formatting.

    Call this after generating a summary from summarize_book.

    Args:
        book_id: The book's library ID.
        summary_text: The Markdown summary text you generated.
        generate_pdf: Whether to also create a PDF version (default True).

    Returns:
        JSON with paths to the saved summary files.
    """
    from .summarizer import save_summary

    result = save_summary(
        book_id=book_id,
        summary_text=summary_text,
        generate_pdf=generate_pdf,
    )

    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def save_research_brief(
    topic: str,
    book_ids: list[str],
    summary_text: str,
    generate_pdf: bool = True,
) -> str:
    """Save a cross-book topic research brief.

    Saves a synthesized summary covering multiple books on a topic.
    Generates both Markdown and PDF versions.

    Call this after generating a summary from summarize_topic.

    Args:
        topic: The research topic title.
        book_ids: List of book IDs that were synthesized.
        summary_text: The Markdown summary text you generated.
        generate_pdf: Whether to create a PDF version (default True).

    Returns:
        JSON with paths to the saved files.
    """
    from .summarizer import save_topic_summary

    result = save_topic_summary(
        topic=topic,
        book_ids=book_ids,
        summary_text=summary_text,
        generate_pdf=generate_pdf,
    )

    return json.dumps(result, ensure_ascii=False)


@mcp.tool()
def prepare_book_for_skill(book_id: str) -> str:
    """Prepare a library book for conversion into an agent skill.

    Checks that the book exists and has extracted text, runs an extraction-health
    probe (clean / degraded / rubble), and returns the content path plus guidance
    for generating a skill with the `book-to-methodology-skill` recipe. This does
    NOT generate the skill — skill generation is an agent task, not a server task;
    this tool hands the calling LLM the inputs and the recipe pointer.

    Args:
        book_id: The book's library ID (from list_library or download_book).

    Returns:
        JSON with the content path(s), an extraction-health verdict, and next-step
        instructions pointing at the book-to-methodology-skill recipe.
    """
    try:
        book = get_book(book_id)
        if not book:
            return json.dumps({"error": f"Book '{book_id}' not found in library."})

        content_path = book.content_path
        if not book.has_content or not os.path.isfile(content_path):
            return json.dumps({
                "error": "No extracted text for this book.",
                "hint": "Re-download as EPUB (search sorts EPUB-first) — large scanned PDFs often have no extractable text.",
            })

        with open(content_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        lines = text.splitlines() or [""]
        garbage = sum(1 for line in lines if line.count("|") > 3 or line.count("`") > 2)
        garbage_pct = round(100 * garbage / len(lines), 1)
        words = len(text.split())

        if garbage_pct >= 30 or (words < 5000 and len(text) < 50000):
            verdict = "rubble"
            rec = ("Extraction is degraded (likely a scanned-image PDF). Re-acquire this book "
                   "as an EPUB via search_books/download_book before building a skill — do not "
                   "build a calculator from this text; its tables/formulas did not survive.")
        elif garbage_pct >= 10 or words < 8000:
            verdict = "degraded"
            rec = "Usable for a reference skill; build a calculator only from prose-verifiable figures."
        else:
            verdict = "clean"
            rec = ("Clean text — safe to build a full study-skill or, if the book has a "
                   "quantitative model, a methodology-skill with a validated calculator.")

        result = {
            "book_id": book.id,
            "title": book.title,
            "author": book.author,
            "content_path": content_path,
            "chars": len(text),
            "words": words,
            "garbage_pct": garbage_pct,
            "extraction_verdict": verdict,
            "recommendation": rec,
            "recipe": "skills/book-to-methodology-skill/SKILL.md",
            "next_step": (
                "If verdict is 'clean' or 'degraded', follow the book-to-methodology-skill "
                "recipe on content_path to generate the skill. If 'rubble', re-download the "
                "book as an EPUB first."
            ),
        }
        if book.has_translation:
            result["translated_path"] = book.translated_path
        return json.dumps(result, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"error": f"prepare_book_for_skill failed: {e}"})


def run_server():
    """Start the MCP server."""
    _validate_deps()
    mcp.run()


if __name__ == "__main__":
    run_server()
