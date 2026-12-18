"""Verified file intake shared by the catalog, command line and MCP tools."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
from threading import Lock
from xml.etree import ElementTree as ET
import zipfile

from . import library

_save_lock = Lock()
MAX_BYTES = 256 * 1024 * 1024
_SOURCES = {"local", "zlibrary"}


def _metadata(path: Path) -> tuple[str, dict[str, str]]:
    with path.open("rb") as stream:
        start = stream.read(1024)
    if start.lstrip().startswith(b"%PDF-"):
        import pymupdf

        try:
            with pymupdf.open(path, filetype="pdf") as doc:
                if doc.needs_pass or not doc.is_pdf or not doc.page_count:
                    raise ValueError
                info = doc.metadata or {}
                return "pdf", {"title": info.get("title"), "author": info.get("author")}
        except (RuntimeError, ValueError, pymupdf.FileDataError) as exc:
            raise ValueError("Choose a readable PDF without a password.") from exc
    if start.startswith(b"PK"):
        try:
            with zipfile.ZipFile(path) as z:
                files = z.infolist()
                if len(files) > 30000 or sum(i.file_size for i in files) > 1024**3:
                    raise ValueError("The expanded EPUB is too large to process.")
                if any(i.flag_bits & 1 for i in files):
                    raise ValueError("Encrypted EPUBs cannot be imported.")

                def part(name):
                    if z.getinfo(name).file_size > 4 * 1024 * 1024:
                        raise ValueError("EPUB metadata is too large.")
                    return z.read(name)

                if part("mimetype").strip() != b"application/epub+zip":
                    raise ValueError("This ZIP is not an EPUB.")
                root = ET.fromstring(part("META-INF/container.xml"))
                package = root.find(".//{*}rootfile")
                if package is None:
                    raise ValueError("Missing EPUB package.")
                doc = ET.fromstring(part(package.attrib["full-path"]))
                if doc.find("{*}spine/{*}itemref") is None:
                    raise ValueError("The EPUB has no reading order.")
                if z.testzip() is not None:
                    raise ValueError("The EPUB is damaged.")
                return "epub", {
                    field: doc.findtext("{*}metadata/{*}" + key) or ""
                    for field, key in (
                        ("title", "title"),
                        ("author", "creator"),
                        ("language", "language"),
                        ("year", "date"),
                    )
                }
        except (
            zipfile.BadZipFile,
            KeyError,
            ET.ParseError,
            RuntimeError,
            NotImplementedError,
        ) as exc:
            raise ValueError("Choose a complete, readable EPUB.") from exc
    raise ValueError(
        "Expected a PDF or EPUB. Check for a sign-in page or incomplete download."
    )


def import_file(
    path: Path,
    *,
    title: str = "",
    author: str = "",
    year: str = "",
    language: str = "",
    source: str = "local",
    original_name: str = "",
    source_id: str = "",
    translate: bool = False,
    project_dir: Path | None = None,
) -> dict:
    """Use the bytes for identity, and keep account details and local paths out of provenance."""
    if source not in _SOURCES:
        raise ValueError("Unknown source. Choose local or zlibrary.")
    if source_id and (
        source != "zlibrary"
        or not re.fullmatch(r"[0-9]{1,20}:[a-zA-Z0-9_-]{1,128}", source_id)
    ):
        raise ValueError("Invalid edition reference.")
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError("Choose a nonempty PDF or EPUB up to 256 MiB.")
    extension, info = _metadata(path)
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "md5").hexdigest()

    def clean(value):
        return " ".join(str(value or "").split())[:500]

    title = (
        clean(title)
        or clean(info.get("title"))
        or clean(Path(original_name or path.name).stem)
    )
    author = clean(author) or clean(info.get("author"))
    year = clean(year) or (re.match(r"\d{4}", info.get("year", "")) or [""])[0]
    language = clean(language) or clean(info.get("language"))
    if not title:
        raise ValueError("Enter a title for this work.")
    with _save_lock:
        prior = next(
            (
                b
                for b in library.list_books()
                if isinstance(b.md5, str) and b.md5.lower() == digest
            ),
            None,
        )
        if prior is not None:
            library.update_import(prior, source_id)
            if project_dir:
                library._copy_to_project(prior, project_dir)
            book = prior
        else:
            book_id = library.generate_book_id(title, author, digest)
            destination = Path(library.LIBRARY_DIR) / book_id
            if destination.exists():
                raise ValueError(
                    "A different or incomplete entry already uses this ID. Check the library."
                )
            book = library.save_book(
                filepath=path,
                title=title,
                author=author,
                year=year,
                language=language,
                extension=extension,
                filesize=f"{path.stat().st_size:,} bytes",
                md5=digest,
                source_url=f"zlibrary/book/{source_id}"
                if source_id
                else f"{source}/md5/{digest}",
                translate=translate,
                project_dir=project_dir,
            )
    return describe(book, prior is not None)


def origin(book: library.BookEntry) -> str:
    location = book.source_url or ""
    if location.startswith("zlibrary/"):
        return "zlibrary"
    if "annas-archive" in location:
        return "annas"
    return "local"


def describe(book: library.BookEntry, prior: bool) -> dict:
    result = {
        "status": "already_downloaded" if prior else "imported",
        "book_id": book.id,
        "title": book.title,
        "author": book.author,
        "year": book.year,
        "language": book.language,
        "format": book.extension,
        "has_content": book.has_content,
        "has_translation": book.has_translation,
        "md5": book.md5,
        "source": origin(book),
        "library_path": book.dir_path,
        "files": {
            "original": book.original_file,
            "content": "content.md" if book.has_content else None,
            "translation": "content_en.md" if book.has_translation else None,
        },
    }
    if not book.has_content:
        result["warning"] = (
            "Original saved. No searchable text was extracted. Check the format or OCR."
        )
    return result
