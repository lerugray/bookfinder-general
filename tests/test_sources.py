"""Offline provider, intake and routing regressions. No real account or library."""

import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import zipfile

import pytest

from bookfinder_general import catalogs, intake, library, mcp_server, search, zlibrary


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "LIBRARY_DIR", str(tmp_path / "library"))
    monkeypatch.setattr(mcp_server, "LIBRARY_DIR", library.LIBRARY_DIR)
    monkeypatch.setattr(mcp_server, "_sync_library", lambda *_: None)
    monkeypatch.setenv("BOOKFINDER_SOURCE", "zlibrary")
    monkeypatch.setenv("BOOKFINDER_ZLIB_BIN", str(tmp_path / "missing"))
    monkeypatch.setattr(
        search, "_find_working_mirror", lambda: pytest.fail("cross-provider request")
    )
    monkeypatch.setattr(
        catalogs, "_get", lambda *args: pytest.fail("unexpected catalog request")
    )


def epub():
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="text.opf"/></rootfiles></container>',
        )
        z.writestr(
            "text.opf",
            """<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">
        <metadata><dc:title>River crossing</dc:title><dc:creator>L. Archer</dc:creator>
        <dc:date>1885-06-01</dc:date><dc:language>en</dc:language></metadata>
        <manifest><item id="ch" href="one.xhtml" media-type="application/xhtml+xml"/></manifest>
        <spine><itemref idref="ch"/></spine></package>""",
        )
        z.writestr(
            "one.xhtml",
            "<html><body><p>The vedettes watched the pontoon train reach the ford.</p></body></html>",
        )
    return f.getvalue()


def pdf():
    import pymupdf

    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_textbox(
            (50, 50, 500, 650),
            "The vedettes watched the pontoon train reach the ford. " * 15,
        )
        doc.set_metadata({"title": "River crossings of 1866", "author": "A. Writer"})
        return doc.tobytes()


CLIENT = r"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args[0] == "search":
    assert args[1:3] == ["--json", "--count"] and args[-2] == "--"
    assert "--page" in args
    if "--language" in args:
        assert args[args.index("--language")+1] == "english"
    print(json.dumps({"books": [
        {"id":"123:cab3", "name":"Archer's \"River\"", "authors":["L. Archer"],
         "extension":"EPUB", "year":"1885", "language":"english", "size":"1 MB", "url":"private-test-link"},
        {"id":"123:cab3", "name":"duplicate", "extension":"epub"},
        {"id":"456:dadf", "name":"March", "extension":"pdf"},
        {"id":"0", "name":"Incomplete"}]}))
elif args[0] == "download":
    assert args[1] == "123:cab3" and "--no-embed" in args and "--json" in args
    dst = Path(args[args.index("--dir")+1]) / "download"
    dst.write_bytes(Path(os.environ["BFG_TEST_FILE"]).read_bytes())
    print(json.dumps({"id":args[1], "path": str(dst), "size":dst.stat().st_size, "name":"River"}))
else:
    sys.exit(2)
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    fake = tmp_path / "test zlib.py"
    fake.write_text(CLIENT)
    fake.chmod(0o700)
    sample = tmp_path / "book.epub"
    sample.write_bytes(epub())
    original = subprocess.run

    def launch(cmd, **kwargs):
        assert cmd[0] == str(fake)
        return original([sys.executable, *cmd], **kwargs)

    monkeypatch.setattr(
        zlibrary, "executable", lambda: str(fake) if fake.exists() else None
    )
    monkeypatch.setattr(subprocess, "run", launch)
    monkeypatch.setenv("BFG_TEST_FILE", str(sample))
    return fake


def invoke(coro):
    return json.loads(asyncio.run(coro))


def test_mcp_round_trip(client, tmp_path):
    result = invoke(mcp_server.search_books("-A title", language="en", page=2))
    assert len(result["results"]) == 2 and "private-test-link" not in str(result)
    row = result["results"][0]
    assert row["source_id"] == "123:cab3" and not row["md5"] and row["format"] == "epub"
    project = tmp_path / "project"
    saved = invoke(
        mcp_server.download_book(
            source=row["source"],
            source_id=row["source_id"],
            title=row["title"],
            file_format=row["format"],
            save_to_project=True,
            project_path=str(project),
            translate=False,
        )
    )
    assert saved["status"] == "downloaded" and saved["has_content"]
    assert Path(saved["project_path"], "original.epub").exists()
    assert (
        saved["md5"]
        == hashlib.md5(Path(os.environ["BFG_TEST_FILE"]).read_bytes()).hexdigest()
    )
    client.unlink()
    assert (
        invoke(mcp_server.download_book(source_id="123:cab3"))["status"]
        == "already_downloaded"
    )
    assert "pontoon" in mcp_server.read_book(saved["book_id"])
    assert json.loads(mcp_server.search_book_content("vedettes"))["count"] == 1
    assert json.loads(mcp_server.list_library())["books"][0]["source"] == "zlibrary"
    other = tmp_path / "renamed.bin"
    other.write_bytes(Path(os.environ["BFG_TEST_FILE"]).read_bytes())
    assert invoke(mcp_server.import_book(str(other)))["book_id"] == saved["book_id"]
    assert len(library.list_books()) == 1


def test_local_epub_and_pdf(tmp_path):
    for name, data, title in (
        ("one.epub", epub(), "River crossing"),
        ("two.pdf", pdf(), "River crossings of 1866"),
    ):
        path = tmp_path / name
        path.write_bytes(data)
        result = invoke(mcp_server.import_book(str(path)))
        assert result["title"] == title and result["has_content"]
        assert "pontoon" in mcp_server.read_book(result["book_id"])
    assert json.loads(mcp_server.search_book_content("pontoon"))["count"] == 2


def test_bad_file(tmp_path):
    path = tmp_path / "book.pdf"
    for body in (b"<html>Sign in</html>", b"", b"PKbroken", b"%PDF-invalid"):
        path.write_bytes(body)
        with pytest.raises(ValueError):
            intake.import_file(path)
    assert not library.list_books()


@pytest.mark.parametrize("code", [3, 4, 130, 2, 0])
def test_safe_failures(client, monkeypatch, code):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess([], code, b"PRIVATE", b"PRIVATE"),
    )
    failure = invoke(mcp_server.search_books("ford"))
    assert "error" in failure and "PRIVATE" not in str(failure)
    if code == 3:
        assert "sign-in" in failure["error"]


def test_no_switch_on_failure(client, monkeypatch):
    def hang(*args, **kwargs):
        raise subprocess.TimeoutExpired("PRIVATE", 90)

    monkeypatch.setattr(subprocess, "run", hang)
    assert "timed out" in invoke(mcp_server.search_books("ford"))["error"]
    client.unlink()
    assert "Install" in invoke(mcp_server.search_books("ford"))["error"]
    for ref in ("", "../", "--debug", "123", "12:h/1"):
        assert "error" in invoke(
            mcp_server.download_book(source="zlibrary", source_id=ref)
        )
    assert "error" in invoke(
        mcp_server.download_book(source="annas", source_id="123:cab3")
    )
    with pytest.raises(ValueError):
        search.get_download_links("", mirror="zlibrary")


@pytest.mark.parametrize(
    "case", ["wrong_id", "missing_id", "size", "link", "external", "html"]
)
def test_untrusted_download(monkeypatch, tmp_path, case):
    locations = []

    def wrong(*args, cwd, timeout):
        path = Path(cwd) / "file"
        locations.append(path)
        outside = tmp_path / "example"
        outside.write_bytes(epub())
        if case == "link":
            path.symlink_to(outside)
        elif case == "external":
            path = outside
        elif case == "html":
            path.write_bytes(b"<html>login</html>")
        else:
            path.write_bytes(epub())
        return {
            "id": {"wrong_id": "123", "missing_id": None}.get(case, "123:abc"),
            "path": str(path),
            "size": 0 if case == "size" else path.stat().st_size,
        }

    monkeypatch.setattr(zlibrary, "_invoke", wrong)
    with pytest.raises((ValueError, ConnectionError)):
        zlibrary.fetch("123:abc")
    assert not locations[0].parent.exists() and not library.list_books()


def test_record_only(monkeypatch):
    def records(url, params):
        if "openlibrary" in url:
            return {
                "docs": [
                    {
                        "key": "/works/OL1W",
                        "title": "The Ford",
                        "author_name": ["Jones"],
                    }
                ]
            }
        assert params["offset"] == 20
        return {
            "message": {
                "items": [
                    {
                        "DOI": "10.2233/test",
                        "title": ["The Ford"],
                        "author": [{"family": "Jones"}],
                        "container-title": ["Quarterly"],
                    }
                ]
            }
        }

    monkeypatch.setattr(catalogs, "_get", records)
    for source, link in (
        ("crossref", "https://doi.org/10.2233/test"),
        ("openlibrary", "https://openlibrary.org/works/OL1W"),
    ):
        row = invoke(mcp_server.search_books("Ford", source=source, page=2))["results"][
            0
        ]
        assert row["record_url"] == link
        assert "error" in invoke(
            mcp_server.download_book(source=source, source_id=row["source_id"])
        )


def test_web_upload_and_routing(client, monkeypatch):
    import app

    monkeypatch.setattr(app, "_last_mirror", "legacy")
    with app.app.test_client() as http:
        assert http.get("/").status_code == 200
        row = http.get("/api/search?q=ford&source=zlibrary&ext=epub").json["results"][0]
        assert app._last_mirror == "legacy"
        assert http.get("/api/links?source=zlibrary&md5=3").status_code == 400
        assert (
            http.post(
                "/api/download", json=row, headers={"Origin": "https://example.com"}
            ).status_code
            == 403
        )
        assert http.post("/api/download", json=row).json["status"] == "downloaded"
        assert (
            http.post("/api/import", data={"file": "arbitrary path"}).status_code == 403
        )
        data = Path(os.environ["BFG_TEST_FILE"]).read_bytes()
        headers = {"X-Bookfinder": "import"}
        assert (
            http.post(
                "/api/import",
                data={"file": (io.BytesIO(data), "renamed.pdf")},
                headers=headers,
            ).json["status"]
            == "already_downloaded"
        )
        assert (
            http.post(
                "/api/import",
                data={"file": (io.BytesIO(b"sign in"), "real.pdf")},
                headers=headers,
            ).status_code
            == 400
        )
        assert len(http.get("/api/library").json["books"]) == 1


def test_defaults_preserve_old_callers(monkeypatch):
    monkeypatch.delenv("BOOKFINDER_SOURCE")
    assert search.default_source() == "openlibrary"
    assert search.default_source(legacy=True) == "annas"
    monkeypatch.setattr(catalogs, "_get", lambda *args: {"docs": []})
    assert invoke(mcp_server.search_books("unlisted"))["results"] == []
    monkeypatch.setattr(zlibrary, "_invoke", lambda *a, **kw: {"books": []})
    assert search.search("ford", mirror="zlibrary") == ([], "zlibrary")


def test_legacy_md5_still_routes(monkeypatch):
    async def original(**kw):
        return json.dumps({"md5": kw["md5"]})

    monkeypatch.setattr(mcp_server, "_download_book_impl", original)
    ident = "f" * 32
    assert invoke(mcp_server.download_book(ident)) == {"md5": ident}
    assert invoke(mcp_server.download_book(source="annas", source_id=ident)) == {
        "md5": ident
    }


def test_stdio_pdf_diagnostics(tmp_path):
    """The PyMuPDF parser must not print messages between JSON-RPC replies."""
    import sys

    path = tmp_path / "article.pdf"
    path.write_bytes(pdf())
    script = """
import asyncio,sys
from bookfinder_general.mcp_server import _validate_deps, import_book
_validate_deps()
print(asyncio.run(import_book(sys.argv[1])))
"""
    env = dict(
        os.environ, BOOKFINDER_LIBRARY=str(tmp_path / "stdio"), BOOKFINDER_SYNC="false"
    )
    run = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        env=env,
        timeout=60,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(run.stdout)["has_content"] is True


def test_reimport_repairs_large_pdf_and_preserves_metadata(tmp_path, monkeypatch):
    from bookfinder_general import extractor

    path = tmp_path / "old.pdf"
    path.write_bytes(pdf())
    digest = hashlib.md5(path.read_bytes()).hexdigest()
    entry = library.save_book(
        path,
        "Historical papers",
        "",
        "",
        "English",
        "pdf",
        "",
        digest,
        "local",
        extract_text=False,
        translate=False,
    )
    metadata = Path(entry.metadata_path)
    metadata.write_text(
        json.dumps({**json.loads(metadata.read_text()), "custom": "preserve"})
    )
    monkeypatch.setattr(extractor, "LARGE_PDF_BYTES", 1)
    monkeypatch.setattr(
        extractor, "_extract_pdf_with_ocr", lambda *a: pytest.fail("unexpected OCR")
    )
    result = intake.import_file(path)
    assert result["status"] == "already_downloaded"
    assert (
        result["has_content"]
        and json.loads(metadata.read_text())["custom"] == "preserve"
    )
    assert "PDF page 1" in mcp_server.read_book(entry.id)
    assert "pontoon" in mcp_server.read_book(entry.id)


def test_image_only_pdf_reports_missing_text(tmp_path, monkeypatch):
    import pymupdf
    from bookfinder_general import extractor

    monkeypatch.setattr(extractor, "LARGE_PDF_BYTES", 1)
    monkeypatch.setattr(extractor, "RAPIDOCR_AVAILABLE", False)
    path = tmp_path / "scanned.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(str(path))
    result = intake.import_file(path)
    assert not result["has_content"] and result["warning"]


def test_remember_edition_when_bytes_match_local_copy(client):
    prior = intake.import_file(Path(os.environ["BFG_TEST_FILE"]))
    first = zlibrary.fetch("123:cab3")
    assert first["book_id"] == prior["book_id"] and first["source"] == "local"
    client.unlink()
    assert zlibrary.fetch("123:cab3")["book_id"] == prior["book_id"]


def test_bad_catalog_does_not_block_local_ui(monkeypatch):
    import app

    monkeypatch.setenv("BOOKFINDER_SOURCE", "misspelled")
    with app.app.test_client() as http:
        response = http.get("/")
        assert response.status_code == 200 and b"BOOKFINDER_SOURCE" in response.data
        assert b'id="tab-import"' in response.data
