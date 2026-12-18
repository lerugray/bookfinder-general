"""Z-Library through heartleo/zlib's non-interactive JSON commands.

The CLI owns sign-in. Never read its profile files or forward raw process output.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock

from . import library
from .intake import describe, import_file

_LANGUAGES = dict(
    zip(
        "en de fr es it ru pt nl pl la zh ja ko ar tr hi cs sv el he uk".split(),
        "english german french spanish italian russian portuguese dutch polish latin chinese japanese korean arabic turkish hindi czech swedish greek hebrew ukrainian".split(),
        strict=True,
    )
)
_REF = re.compile(r"[0-9]{1,20}:[a-zA-Z0-9_-]{1,128}")
_download_lock = Lock()


class ClientError(ConnectionError):
    """A user-facing failure, with no provider response or account details."""


def executable() -> str | None:
    override = os.environ.get("BOOKFINDER_ZLIB_BIN", "").strip()
    if override:
        return shutil.which(os.path.expanduser(override))
    private = Path.home() / ".local/share/bookfinder-general/bin/zlib"
    return shutil.which(str(private)) or shutil.which("zlib")


def _invoke(*args: str, cwd: str, timeout: int) -> dict:
    binary = executable()
    if not binary:
        raise ClientError(
            "Install the heartleo/zlib client and sign in locally, or import a file."
        )
    try:
        result = subprocess.run(
            [str(Path(binary).absolute()), *args],
            cwd=cwd,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ClientError(
            "Z-Library timed out. Check the connection before retrying."
        ) from None
    except OSError:
        raise ClientError("Could not start zlib. Check BOOKFINDER_ZLIB_BIN.") from None
    if result.returncode:
        raise ClientError(
            {
                3: "Z-Library needs a local client sign-in. You can also import a PDF or EPUB from your browser downloads.",
                4: "Z-Library is unreachable. Check the connection and the domain in the local client.",
                130: "Z-Library request cancelled.",
            }.get(
                result.returncode,
                "Z-Library could not complete this request. Check the edition, client version and daily allowance.",
            )
        )
    try:
        obj = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise ClientError("The zlib client did not return valid JSON.") from None
    if not isinstance(obj, dict):
        raise ClientError("Unexpected response from the zlib client.")
    return obj


def _field(value) -> str:
    return " ".join(str(value or "").split())[:500]


def find(query: str, *, lang: str, ext: str, page: int, content: str, sort: str):
    from .search import SearchResult, _rank_by_relevance

    if not query.strip():
        raise ValueError("Enter a title, author, ISBN or topic.")
    if not isinstance(page, int) or page < 1:
        raise ValueError("Choose a positive page number.")
    if content:
        raise ValueError(
            "Z-Library does not support the Anna’s Archive content-type filter. Leave Type set to All."
        )
    args = ["search", "--json", "--count", "20", "--page", str(page)]
    if ext and ext.lower() not in {"pdf", "epub"}:
        raise ValueError("Choose PDF or EPUB for Z-Library research imports.")
    for fmt in [ext.lower()] if ext else ["epub", "pdf"]:
        args += ["--ext", fmt]
    if lang:
        args += ["--language", _LANGUAGES.get(lang.lower(), lang.lower())]
    if sort:
        if sort not in {
            "bestmatch",
            "year",
            "title",
            "titleA",
            "filesize",
            "filesizeA",
            "date",
            "popular",
        }:
            raise ValueError("Unsupported Z-Library sort order.")
        args += ["--order", sort]
    with TemporaryDirectory(prefix="bookfinder-search-") as tmp:
        obj = _invoke(*args, "--", query.strip(), cwd=tmp, timeout=90)
    books = obj.get("books")
    if not isinstance(books, list):
        raise ClientError("The zlib client returned no books field. Check its version.")
    rows, seen = [], set()
    for book in books:
        if not isinstance(book, dict):
            continue
        ref = _field(book.get("id"))
        title = _field(book.get("name"))
        if not title or not _REF.fullmatch(ref) or ref in seen:
            continue
        fmt = _field(book.get("extension")).lower().lstrip(".")
        if fmt not in {"pdf", "epub"} or (ext and fmt != ext.lower()):
            continue
        authors = book.get("authors") or []
        author = (
            ", ".join(_field(a) for a in authors)
            if isinstance(authors, list)
            else _field(authors)
        )
        seen.add(ref)
        rows.append(
            SearchResult(
                title=title,
                author=author,
                publisher=_field(book.get("publisher")),
                year=_field(book.get("year")),
                language=_field(book.get("language")).title(),
                extension=fmt,
                filesize=_field(book.get("size")),
                md5="",
                url="",
                source="zlibrary",
                source_id=ref,
                description=_field(book.get("description")),
            )
        )
    if books and not rows:
        raise ClientError(
            "No usable Z-Library PDF or EPUB references in this response. Check the client and filters."
        )
    return rows if sort else _rank_by_relevance(rows, query)


def fetch(
    ref: str,
    *,
    title="",
    author="",
    year="",
    language="",
    translate=False,
    project_dir: Path | None = None,
) -> dict:
    """Import exactly one edition. An already imported reference costs no further download."""
    if not isinstance(ref, str) or not _REF.fullmatch(ref):
        raise ValueError("Use the complete Z-Library source_id from search_books.")
    with _download_lock:
        for entry in library.list_books():
            if entry.source_url == f"zlibrary/book/{ref}" or ref in entry.zlibrary_ids:
                if project_dir:
                    library._copy_to_project(entry, project_dir)
                return describe(entry, True)
        with TemporaryDirectory(prefix="bookfinder-zlib-") as tmp:
            obj = _invoke(
                "download",
                ref,
                "--dir",
                tmp,
                "--no-embed",
                "--json",
                cwd=tmp,
                timeout=180,
            )
            name = obj.get("path")
            if not isinstance(name, str) or not name or obj.get("id") != ref:
                raise ClientError(
                    "The client returned an invalid file or a different edition."
                )
            path = Path(name)
            if (
                not path.is_absolute()
                or path.is_symlink()
                or path.resolve().parent != Path(tmp).resolve()
                or not path.is_file()
            ):
                raise ClientError("Expected a file in the private download directory.")
            if (
                type(obj.get("size")) is not int
                or obj["size"] <= 0
                or obj["size"] != path.stat().st_size
            ):
                raise ClientError("The saved file size differs from the client report.")
            result = import_file(
                path,
                title=title or _field(obj.get("name")),
                author=author,
                year=year,
                language=language,
                source="zlibrary",
                source_id=ref,
                translate=translate,
                project_dir=project_dir,
            )
            if result["status"] == "imported":
                result["status"] = "downloaded"
            return result
