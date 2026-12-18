"""PDF/EPUB to Markdown extraction for BookFinder."""

import os
import re
import sys

try:
    from rapidocr import RapidOCR
    RAPIDOCR_AVAILABLE = True
except ImportError:
    try:
        from rapidocr_onnxruntime import RapidOCR
        RAPIDOCR_AVAILABLE = True
    except ImportError:
        RapidOCR = None
        RAPIDOCR_AVAILABLE = False


def extract_to_markdown(filepath: str) -> str:
    """
    Extract text content from a PDF or EPUB file and return as markdown.

    Uses pymupdf4llm for high-quality extraction that preserves:
    - Headings and structure
    - Tables
    - Lists
    - Image references
    - Page breaks
    """
    ext = os.path.splitext(filepath)[1].lower()

    if ext == ".pdf":
        return _extract_pdf(filepath)
    elif ext == ".epub":
        return _extract_epub(filepath)
    elif ext == ".djvu":
        return _extract_djvu(filepath)
    elif ext in (".mobi", ".azw3", ".fb2"):
        return _extract_ebook(filepath)
    else:
        raise ValueError(f"Unsupported file format: {ext}")


LARGE_PDF_BYTES = 25 * 1024 * 1024


def _embedded_pdf_text(filepath: str) -> str:
    """Keep the page index even when printed page numbers differ from the scan."""
    import pymupdf

    pages = []
    with pymupdf.open(filepath) as doc:
        for number, page in enumerate(doc, 1):
            text = page.get_text("text", sort=True).strip()
            if text:
                pages.append(f"## PDF page {number}\n\n{_clean_markdown(text)}")
    return "\n\n".join(pages)


def _extract_pdf(filepath: str) -> str:
    """Extract markdown from PDF using pymupdf4llm, with OCR fallback for scanned PDFs."""
    if os.path.getsize(filepath) > LARGE_PDF_BYTES:
        text = _embedded_pdf_text(filepath)
        if not text and RAPIDOCR_AVAILABLE:
            return _extract_pdf_with_ocr(filepath)
        return text

    import pymupdf4llm

    md_text = pymupdf4llm.to_markdown(filepath)
    cleaned = _clean_markdown(md_text)

    # If extraction returned very little text, the PDF is likely scanned images
    if len(cleaned) < 500 and RAPIDOCR_AVAILABLE:
        print(f"[bookfinder] PDF text extraction returned {len(cleaned)} chars, trying OCR...", file=sys.stderr)
        ocr_text = _extract_pdf_with_ocr(filepath)
        if ocr_text and len(ocr_text) > len(cleaned):
            return ocr_text

    return cleaned


def _extract_pdf_with_ocr(filepath: str) -> str:
    """Extract text from a scanned PDF using RapidOCR (page-by-page image OCR)."""
    import pymupdf

    ocr = RapidOCR()
    doc = pymupdf.open(filepath)
    text_parts = []

    for page_num in range(len(doc)):
        page = doc[page_num]
        # Render page as image (300 DPI for decent OCR quality)
        pix = page.get_pixmap(dpi=200)
        img_bytes = pix.tobytes("png")

        # OCR the image (modern v3 returns an object; legacy v1 returns a tuple)
        result = ocr(img_bytes)
        page_text = _rapidocr_result_to_text(result)
        if page_text.strip():
            text_parts.append(f"<!-- Page {page_num + 1} -->\n\n{page_text.strip()}")

        if (page_num + 1) % 50 == 0:
            print(f"[bookfinder] OCR progress: {page_num + 1}/{len(doc)} pages", file=sys.stderr)

    page_count = len(doc)
    doc.close()
    print(f"[bookfinder] OCR complete: {page_count} pages processed", file=sys.stderr)
    return _clean_markdown("\n\n---\n\n".join(text_parts))


def _rapidocr_result_to_text(result) -> str:
    """Normalize RapidOCR output from modern v3 or legacy v1 into plain text."""
    if result is None:
        return ""

    # Modern rapidocr v3: RapidOCROutput with .txts
    if hasattr(result, "txts"):
        return "\n".join(result.txts or [])

    # Legacy rapidocr_onnxruntime v1: (result_list, _)
    if isinstance(result, tuple):
        result = result[0]
    if result is None:
        return ""

    if isinstance(result, list):
        lines = []
        for line in result:
            if isinstance(line, (list, tuple)) and len(line) >= 2:
                lines.append(str(line[1]))
            elif isinstance(line, str):
                lines.append(line)
        return "\n".join(lines)

    return ""


def _extract_epub(filepath: str) -> str:
    """Extract text from EPUB files."""
    import zipfile
    import warnings
    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

    text_parts = []

    with zipfile.ZipFile(filepath, "r") as zf:
        for name in zf.namelist():
            if name.endswith((".xhtml", ".html", ".htm", ".xml")) and not name.endswith(("container.xml", "content.opf", ".opf")):
                with zf.open(name) as f:
                    soup = BeautifulSoup(f.read(), "lxml")

                    # Remove scripts and styles
                    for tag in soup(["script", "style"]):
                        tag.decompose()

                    # Convert headings
                    for i in range(1, 7):
                        for h in soup.find_all(f"h{i}"):
                            h.string = f"{'#' * i} {h.get_text(strip=True)}"

                    text = soup.get_text(separator="\n")
                    if text.strip():
                        text_parts.append(text.strip())

    return _clean_markdown("\n\n".join(text_parts))


def _extract_djvu(filepath: str) -> str:
    """Extract text from DJVU files using pymupdf."""
    import pymupdf

    doc = pymupdf.open(filepath)
    text_parts = []

    for page_num in range(len(doc)):
        page = doc[page_num]
        text = page.get_text()
        if text.strip():
            text_parts.append(f"<!-- Page {page_num + 1} -->\n\n{text.strip()}")

    doc.close()
    return _clean_markdown("\n\n---\n\n".join(text_parts))


def _extract_ebook(filepath: str) -> str:
    """Fallback extraction for other ebook formats using pymupdf."""
    import pymupdf

    try:
        doc = pymupdf.open(filepath)
        text_parts = []

        for page_num in range(len(doc)):
            page = doc[page_num]
            text = page.get_text()
            if text.strip():
                text_parts.append(text.strip())

        doc.close()
        return _clean_markdown("\n\n".join(text_parts))
    except Exception as e:
        raise ValueError(f"Could not extract text from {filepath}: {e}")


def _clean_markdown(text: str) -> str:
    """Clean up extracted markdown text."""
    # Remove excessive blank lines
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    # Remove trailing whitespace on lines
    text = re.sub(r"[ \t]+\n", "\n", text)
    # Fix broken words from line wrapping (common in PDFs)
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return text.strip()
