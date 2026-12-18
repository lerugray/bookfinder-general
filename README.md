<div align="center">

<img src="assets/witchfinder.png" alt="Witchfinder General woodcut, c. 1600s" width="300">

# Bookfinder General

*Hwæt! Hwær sind þā bēc?*

**Where are the books?**

Bookfinder General searches book and journal catalogs, imports PDFs and EPUBs, and lets you look up a passage across your own library. Use the browser, command line or an MCP client.

[Get Bookfinder General](#quick-start) · [Choose a catalog](#choose-a-catalog) · [Use the MCP tools](#mcp-tools)

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-3776ab?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![MCP](https://img.shields.io/badge/MCP-compatible-00d4ff?style=flat-square)](https://modelcontextprotocol.io)
[![License: MIT](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)

<br>

*Named after the [Witchfinder General](https://en.wikipedia.org/wiki/Witchfinder_General). Hunts books, not witches.*

</div>

---

### A dedication to Anna’s Archive

> To Anna’s Archive, which hath so often found us the very book we sought, and twelve more we knew not that we wanted till four of the clock.
>
> By order of the Bookfinder General, let the said volumes be shelved at once. The floorboards do complain.

## New in 0.4.0

Look up a book in Open Library, follow a journal article’s DOI through Crossref or search with the optional Z-Library client. Already have the files? Drop them on the **Import** tab. Bookfinder checks for duplicates and can now recover the text layer from large library scans.

Use only material you’re entitled to download. Check the terms that apply where you live.

## What it does

A search for a campaign often turns up books in several languages, articles in different journals and scans with little searchable text. Bookfinder keeps the original file, extracts what it can and gives each work a library ID you can cite in a project.

| Feature | Description |
|---------|-------------|
| **Discovery** | Open Library book records and Crossref journal articles with DOI links |
| **Import** | Add local PDFs or EPUBs, including article PDFs. Check the bytes and skip duplicates |
| **File sources** | Optional Z-Library client and the legacy Anna’s Archive integration |
| **Extract** | PDF and EPUB to Markdown, with optional OCR for scans |
| **Translate** | Optional translation through Google Translate. Local imports leave it off by default |
| **Summarize** | Research summaries with [stop-slop](https://github.com/hardikpandya/stop-slop) rules so they read like a person wrote them |
| **PDF Reports** | Cover pages, headings, page numbers. Proper typography |
| **Topic Briefs** | Combine multiple books into one research brief |
| **Library** | Organized collection with metadata, full-text search, git sync |
| **Book → Skill** | Build a [reference or calculator](#book--skill) from a book in your library |

---

## Book → Skill

The [skill builder](skills/README.md) turns a book into a reference your assistant can consult. A glossary and chapter index help it find the right passage. Where the author gives a quantitative method, a calculator can check the arithmetic against worked examples.

Start with `prepare_book_for_skill`. It checks the extraction so you can catch a scrambled table before building a calculator around it.

Two examples in [skills/examples](skills/examples/) show how this works.

- **Macedonian logistics** uses Donald Engels’s figures to estimate the grain, water and pack animals an army needs for a march.
- **Macedonian phalanx** uses the formation described by Taylor to calculate frontage, rank depth and the number of sarissa points projecting beyond the front rank.

## Quick Start

### Install

Use Python 3.11 or newer. The GitHub source archive includes the web app, command line, MCP server and examples. You can also clone the repository.

```bash
git clone https://github.com/lerugray/bookfinder-general.git
cd bookfinder-general
python -m pip install -e .
```

The browser automation and OCR packages are optional.

```bash
pip install -e ".[browser]"    # For legacy Anna’s Archive searches
playwright install chromium

pip install -e ".[ocr]"        # OCR for scanned PDFs
```

Check your installation with the doctor.

```bash
python -m bookfinder_general doctor
```

The doctor checks dependencies, library access and the optional client installation. It does not verify a remote account.

### Choose a catalog

- **Open Library** opens a book record with editions and access options.
- **Crossref** finds journal articles. Follow the DOI to the publisher to check access.
- **Import** accepts a PDF or EPUB already on this computer. Drop files on the Import tab or use the command below. Bookfinder uses the title and author in the file where available. The original filename provides a fallback title. Local imports do not trigger git sync.
- **Z-Library** uses a separately installed [heartleo/zlib](https://github.com/heartleo/zlib) client. The adapter targets the JSON interface in v0.0.17. It requires a valid client sign-in. Verify the service independently before signing in. Never send login details to an assistant, export browser cookies or override a domain warning. Only select files you have permission to download.
- **Anna’s Archive** keeps the legacy browser integration for existing users. Its availability depends on the service.

The web app, command line and MCP tools default to Open Library. A query goes only to the selected catalog. Open Library and Crossref return **records**, so a result does not guarantee full text. Once you obtain a copy, import it to make it searchable. No sign-in or Playwright installation is required for record search or import.

```bash
python main.py --source openlibrary "Carl von Clausewitz"
python main.py --source crossref "Franco-Prussian War"
python main.py --import-file "/path/to/article.pdf"
python main.py --source zlibrary --lang en --ext epub "On War"
```

For Z-Library, set `BOOKFINDER_ZLIB_BIN` to the client executable if it is outside the usual search path. Bookfinder also recognizes `~/.local/share/bookfinder-general/bin/zlib`. It never asks for a password. Choose the edition deliberately. A download can use part of your account allowance. The adapter checks the full ID, file size and actual file type before adding it to the library. It checks previously imported edition IDs before requesting a file again and compares file digests after retrieval.

For Python callers, `search(query, source="zlibrary")` returns `(rows, "zlibrary")`. Pass a row’s `source_id` to `bookfinder_general.zlibrary.fetch`. Calls to `search(query)` without a source or configuration retain the legacy Anna’s Archive default, so existing scripts expecting an MD5 keep working.

### Use

The GitHub release also offers a Python wheel for the MCP server and library. Use the source archive or a clone for `app.py`, `main.py` and the bundled skills.

<table>
<tr>
<td width="50%">

#### Web UI

On Windows, double-click `START.bat`. On any platform, run the following from the source directory.

```bash
python app.py
```

Open [localhost:5000](http://localhost:5000) in your browser.

</td>
<td width="50%">

#### MCP Server

Add the following entry to your MCP client. Replace `python` with the full path to your virtual environment’s Python if needed.

```json
{
  "mcpServers": {
    "bookfinder-general": {
      "command": "python",
      "args": ["-m", "bookfinder_general.mcp_server"]
    }
  }
}
```

Restart your MCP client after upgrading. It should list 11 Bookfinder tools.

</td>
</tr>
</table>

#### Asking your assistant

> Search my library for rail movements around Metz. If the book is missing, find Open Library records and Crossref articles, with links.
>
> Import my selected article PDF and show the passages that mention the Moselle.

For file results, pass `source` and `source_id` directly from `search_books` to `download_book` along with the bibliographic fields. For Z-Library, leave `md5` empty. For record results use `record_url`. Use `import_book(filepath=...)` to index a local file. Translation can send text to an external service. Set `translate=false` on downloads when that is inappropriate.

---

## MCP Tools

| Tool | Purpose |
|------|---------|
| `search_books` | Find books or articles in a selected catalog |
| `import_book` | Index a selected PDF or EPUB by path without a catalog account |
| `download_book` | Save an edition with extracted text and optional translation |
| `read_book` | Read a book's extracted text (returns English translation for foreign books) |
| `list_library` | Browse and filter your research library |
| `search_book_content` | Full-text search across all downloaded books |
| `summarize_book` | Prepare book content with summary instructions and stop-slop rules |
| `summarize_topic` | Prepare multi-book content for topic synthesis |
| `save_book_summary` | Save a generated summary as Markdown + polished PDF |
| `save_research_brief` | Save a cross-book topic brief as Markdown + PDF |
| `prepare_book_for_skill` | Health-check a library book and prep it for the Book → Skill generator |

---

## Library Structure

Bookfinder keeps one folder per book in `~/Research/BookFinder/` by default.

```
~/Research/BookFinder/
│
├── der-italienische-feldzug-1859-moltke-11ca3de1/
│   ├── original.pdf              # Downloaded file
│   ├── content.md                # Extracted text as Markdown
│   ├── content_en.md             # English translation (if non-English)
│   ├── summary.md                # Research summary
│   ├── summary.pdf               # Polished PDF report
│   └── metadata.json             # Title, author, year, source, etc.
│
└── _topics/
    └── italian-unification-wars/
        ├── summary.md            # Cross-book synthesis
        ├── summary.pdf           # PDF research brief
        └── metadata.json         # Topic metadata + source book IDs
```

---

## How It Works

### File checks

Each local or Z-Library import accepts a single readable PDF or EPUB up to 256 MiB. The browser sends selected files to the local server only. If extraction fails, the import reports that the original was saved without searchable text. A file’s MD5 identifies matching bytes across filenames. Z-Library edition references stay separate from these hashes. Legacy download links use the existing Anna’s Archive provider.

### Text Extraction

The MCP file search puts EPUBs first because they often contain useful text. Some books consist of scanned images. For PDFs over 25 MiB, Bookfinder reads the embedded text and marks each page by its position in the PDF. Printed page numbers can differ. Re-import a previously skipped PDF to index it without duplicating the book. Image-only files still need OCR.

[pymupdf4llm](https://github.com/pymupdf/RAG) handles text-based PDFs. [BeautifulSoup](https://www.crummy.com/software/BeautifulSoup/) handles EPUBs, including non-standard formats that use `.xml` content files instead of `.xhtml`. For scanned PDFs, install the optional `[ocr]` extra and [RapidOCR](https://github.com/RapidAI/RapidOCR) kicks in when regular extraction comes back empty.

### Translation

MCP downloads translate non-English books via [Google Translate](https://github.com/nidhaloff/deep-translator) unless you turn translation off. Browser imports and Z-Library downloads through the browser or command line leave translation off.

### Library Sync

MCP downloads can use `BOOKFINDER_SYNC=true` with a library that already has a Git remote. This may publish the original, text and metadata. Keep sync off for private research. Check the remote and your ignore rules before opting in. Local file imports do not initiate a sync.

### Summary Generation

Summaries run through embedded [stop-slop](https://github.com/hardikpandya/stop-slop) rules that strip out AI writing patterns so the output reads like a person wrote it. PDF reports use [fpdf2](https://py-pdf.github.io/fpdf2/) with cover pages, headings, and page numbers.

---

## Configuration

| Variable | Description | Default |
|----------|-------------|---------|
| `BOOKFINDER_SOURCE` | `openlibrary`, `crossref`, `zlibrary` or `annas` | Open Library in the apps, legacy Anna’s Archive for direct Python calls |
| `BOOKFINDER_ZLIB_BIN` | Path to the optional client executable | Local install, then `PATH` |
| `ANNAS_KEY` | Optional legacy membership key | *(none)* |
| `BOOKFINDER_LIBRARY` | Path to your research library | `~/Research/BookFinder` |
| `BOOKFINDER_HEADLESS` | Set to `false` for visible browser window | `true` |
| `BOOKFINDER_SYNC` | Auto-commit library to git after downloads | `false` |

---

## Tech Stack

| Component | Library | Purpose |
|-----------|---------|---------|
| Browser | [Playwright](https://playwright.dev/) | Legacy catalog search |
| Extraction | [pymupdf4llm](https://github.com/pymupdf/RAG) | PDF/EPUB to Markdown |
| OCR | [RapidOCR](https://github.com/RapidAI/RapidOCR) | Scanned PDF fallback (optional) |
| Translation | [deep-translator](https://github.com/nidhaloff/deep-translator) | Google Translate |
| PDF Reports | [fpdf2](https://py-pdf.github.io/fpdf2/) | Summary PDF generation |
| MCP Server | [MCP SDK](https://modelcontextprotocol.io/) | Works with any MCP client |
| Web UI | [Flask](https://flask.palletsprojects.com/) | Browser interface |
| CLI | [Rich](https://github.com/Textualize/rich) | Terminal interface |
| Parsing | [BeautifulSoup](https://www.crummy.com/software/BeautifulSoup/) | HTML parsing |
| Writing Quality | [stop-slop](https://github.com/hardikpandya/stop-slop) | Anti-AI-slop rules (embedded) |

---

## License

[MIT license](LICENSE)

---

🎸 [*Witchfinder General* by Witchfinder General](https://www.youtube.com/watch?v=4bw-G4Ubof8)
