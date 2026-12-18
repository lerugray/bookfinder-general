"""Bookfinder General - Web UI with search, download, and library management."""

import atexit
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import os
import sys

from flask import Flask, jsonify, render_template, request

from bookfinder_general.browser import close_browser
from bookfinder_general.config import LIBRARY_DIR
from bookfinder_general.intake import MAX_BYTES, import_file, origin
from bookfinder_general.zlibrary import executable, fetch
from bookfinder_general.download import try_download_from_links
from bookfinder_general.library import (
    get_book_content,
    list_books,
    save_book,
    search_library,
)
from bookfinder_general.search import default_source, get_download_links, search

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_BYTES + 1024 * 1024
app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1", "[::1]"]


@app.before_request
def same_site():
    caller = request.headers.get("Origin")
    if (request.headers.get("Sec-Fetch-Site") == "cross-site" or
            (caller and caller != request.host_url.rstrip("/"))):
        return jsonify(error="Open Bookfinder locally to use the library."), 403


@app.errorhandler(413)
def too_large(error):
    return jsonify(error="Choose a PDF or EPUB up to 256 MiB."), 413


# Track the last working mirror across requests
_last_mirror = None


@app.route("/")
def index():
    try:
        selected = default_source()
        warning = ""
    except ValueError as exc:
        selected = "openlibrary"
        warning = f"{exc} Showing Open Library. You can still import files."
    return render_template("index.html", source=selected, installed=bool(executable()), warning=warning)


@app.post("/api/import")
def api_import():
    """Only accept selected file bytes, never a client-provided filesystem path."""
    if request.headers.get("X-Bookfinder") != "import":
        return jsonify(error="Use the local Import tab."), 403
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return jsonify(error="Choose a PDF or EPUB file."), 400
    try:
        with TemporaryDirectory(prefix="bookfinder-import-") as tmp:
            path = Path(tmp) / "upload"
            upload.save(path)
            result = import_file(
                path, original_name=Path(upload.filename).name,
                source=request.form.get("source", "local"),
                title=request.form.get("title", ""), author=request.form.get("author", ""),
                year=request.form.get("year", ""),
            )
            return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except OSError:
        return jsonify(error="Could not save this file. Check the library and free space."), 500


@app.route("/api/search")
def api_search():
    global _last_mirror

    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "No query provided", "results": []})

    lang = request.args.get("lang", "")
    ext = request.args.get("ext", "")
    content = request.args.get("content", "")

    try:
        source = request.args.get("source") or default_source()
        results, mirror = search(
            query=query, lang=lang, ext=ext, content=content, source=source,
            page=int(request.args.get("page", 1)), mirror=_last_mirror if source == "annas" else None,
        )
        if source == "annas":
            _last_mirror = mirror

        return jsonify({
            "results": [
                {
                    "title": r.title,
                    "author": r.author,
                    "year": r.year,
                    "language": r.language,
                    "extension": r.extension,
                    "filesize": r.filesize,
                    "md5": r.md5, "publisher": r.publisher,
                    "source": r.source, "source_id": r.source_id or r.md5,
                    "url": r.url,
                    "description": r.description,
                }
                for r in results
            ],
            "mirror": mirror,
        })

    except (ConnectionError, ValueError) as e:
        return jsonify({"error": str(e), "results": []})
    except Exception as e:
        return jsonify({"error": f"Unexpected error: {e}", "results": []})


@app.route("/api/links")
def api_links():
    global _last_mirror

    md5 = request.args.get("md5", "").strip()
    if request.args.get("source", "annas") != "annas" or not re.fullmatch(r"[0-9a-fA-F]{32}", md5):
        return jsonify(error="Choose an Anna’s Archive result.", links=[]), 400

    try:
        links = get_download_links(md5, mirror=_last_mirror)
        return jsonify({"links": links})
    except ConnectionError as e:
        return jsonify({"error": str(e), "links": []})
    except Exception as e:
        return jsonify({"error": f"Unexpected error: {e}", "links": []})


@app.route("/api/download", methods=["POST"])
def api_download():
    """Download a book, extract text, translate, and save to library."""
    data = request.get_json()
    if not isinstance(data, dict):
        return jsonify(error="Choose a search result."), 400
    source = data.get("source", "annas")
    if source == "zlibrary":
        if data.get("md5") or data.get("extension", "pdf") not in ("pdf", "epub"):
            return jsonify(error="Choose a Z-Library PDF or EPUB result."), 400
        try:
            return jsonify(fetch(
                data.get("source_id"), title=data.get("title"), author=data.get("author"),
                year=data.get("year"), language=data.get("language"),
            ))
        except (ValueError, ConnectionError) as exc:
            return jsonify(error=str(exc)), 400
        except OSError:
            return jsonify(error="Could not save the file to the library."), 500
    md5 = data.get("md5") or data.get("source_id")
    if (source != "annas" or not isinstance(md5, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", md5)
            or data.get("source_id", md5) != md5):
        return jsonify(error="Choose a downloadable edition from the search results."), 400
    title = data.get("title", "Unknown")
    author = data.get("author", "")
    year = data.get("year", "")
    language = data.get("language", "")
    extension = data.get("extension", "pdf")

    # Check if already in library
    existing = [b for b in list_books() if b.md5 == md5]
    if existing:
        book = existing[0]
        return jsonify({
            "status": "already_downloaded",
            "book_id": book.id,
            "title": book.title,
            "has_content": book.has_content,
            "has_translation": book.has_translation,
        })

    # Get download links
    try:
        links = get_download_links(md5, mirror=_last_mirror)
    except Exception as e:
        return jsonify({"error": f"Could not get download links: {e}"})

    if not links:
        return jsonify({"error": "No download links found."})

    # Download to temp location
    import tempfile
    temp_dir = tempfile.mkdtemp(prefix="bookfinder_")

    filepath = try_download_from_links(
        links=links, title=title, extension=extension, download_dir=temp_dir,
    )

    if not filepath:
        return jsonify({"error": "Download failed — all mirrors were unavailable."})

    # Detect actual extension
    actual_ext = os.path.splitext(filepath)[1].lstrip(".").lower()
    if actual_ext:
        extension = actual_ext

    # Save to library
    try:
        should_translate = language and language.lower() not in ("english", "en")
        entry = save_book(
            filepath=filepath,
            title=title,
            author=author,
            year=year,
            language=language,
            extension=extension,
            filesize="",
            md5=md5,
            source_url=f"annas-archive/md5/{md5}",
            extract_text=True,
            translate=should_translate,
        )
    except Exception as e:
        return jsonify({"error": f"Processing failed: {e}"})

    # Clean up
    try:
        os.remove(filepath)
        os.rmdir(temp_dir)
    except Exception:
        pass

    return jsonify({
        "status": "downloaded",
        "book_id": entry.id,
        "title": entry.title,
        "has_content": entry.has_content,
        "has_translation": entry.has_translation,
        "library_path": entry.dir_path,
    })


@app.route("/api/library")
def api_library():
    """List books in the library."""
    query = request.args.get("q", "")
    books = list_books(query)

    return jsonify({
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
        "library_path": LIBRARY_DIR,
    })


@app.route("/api/library/<book_id>/content")
def api_book_content(book_id):
    """Get extracted text content of a book."""
    translated = request.args.get("translated", "true").lower() == "true"
    content = get_book_content(book_id, translated=translated)

    if content is None:
        return jsonify({"error": "Book not found or no content available."})

    return jsonify({"content": content, "book_id": book_id})


@app.route("/api/library/search")
def api_library_search():
    """Full-text search across library books."""
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "No query", "results": []})

    results = search_library(query)
    return jsonify({"results": results, "query": query})


atexit.register(close_browser)


if __name__ == "__main__":
    print("\n  Bookfinder General is running!", file=sys.stderr)
    print(f"  Library: {LIBRARY_DIR}", file=sys.stderr)
    print("  Open your browser to: http://localhost:5000\n", file=sys.stderr)
    app.run(debug=False, port=5000)
