"""Environment health check: `bookfinder doctor`.

One command that answers "why isn't this working?" for a fresh install:
every dependency, the browser binary, the membership key, and the write
paths, each with a fix hint. Exists because real first-run failures are
almost always environmental (a Python too old for a pinned wheel, a
Playwright package without its browser, an OCR package that has no wheels
for this Python) and the errors they produce point everywhere but the cause.
"""

import importlib
import os
import sys

from rich.console import Console
from rich.table import Table

console = Console()

# (label, module, required, hint-if-missing)
_CHECKS = [
    ("Core: requests", "requests", True, "pip install -e ."),
    ("Core: beautifulsoup4", "bs4", True, "pip install -e ."),
    ("Core: MCP server", "mcp", True, "pip install -e ."),
    ("PDF text extraction", "pymupdf4llm", True, "pip install -e ."),
    ("Translation", "deep_translator", True, "pip install -e ."),
    ("PDF re-generation", "fpdf", True, "pip install -e ."),
]


def _check_module(module: str) -> bool:
    try:
        importlib.import_module(module)
        return True
    except ImportError:
        return False


def _ocr_status() -> tuple[bool, str, str]:
    """OCR is optional; either the modern or legacy package satisfies it."""
    if _check_module("rapidocr"):
        return True, "ok (rapidocr, modern)", ""
    if _check_module("rapidocr_onnxruntime"):
        return True, "ok (rapidocr-onnxruntime, legacy)", ""
    return False, "not installed (optional)", 'pip install -e \".\\[ocr]\"'


def _browser_status(launch: bool) -> tuple[bool, str, str]:
    """Playwright package + Chromium binary. Optional but strongly recommended."""
    if not _check_module("playwright"):
        return False, "playwright not installed (optional)", 'pip install -e \".\\[browser]\" && playwright install chromium'
    if not launch:
        return True, "package ok (browser launch skipped)", ""
    try:
        from .browser import ensure_browser_ready

        ensure_browser_ready()
        return True, "ok (Chromium launches)", ""
    except Exception as e:  # noqa: BLE001 - every failure here is a report, not a crash
        return False, "package ok, browser broken", str(e).split("\n")[0][:100]


def run_doctor(launch_browser: bool = True) -> int:
    """Run all checks, print the report, return a shell exit code.

    Args:
        launch_browser: When True (CLI default), actually launch Chromium —
            the only check that catches a missing browser binary. Tests and
            constrained environments pass False.

    Returns:
        0 when every REQUIRED component is healthy, 1 otherwise. Optional
        components (OCR, browser, membership key) never fail the exit code;
        they are reported with install hints instead.
    """
    table = Table(title="bookfinder doctor", show_header=True, header_style="bold cyan")
    table.add_column("Component", min_width=24)
    table.add_column("Status", min_width=18)
    table.add_column("Fix", min_width=30)

    ok_required = True

    py_ok = sys.version_info >= (3, 11)
    table.add_row(
        "Python",
        f"[green]{sys.version.split()[0]}[/]" if py_ok else f"[red]{sys.version.split()[0]} (need 3.11+)[/]",
        "" if py_ok else "install Python 3.11 or newer",
    )
    ok_required = ok_required and py_ok

    for label, module, required, hint in _CHECKS:
        present = _check_module(module)
        if present:
            table.add_row(label, "[green]ok[/]", "")
        else:
            table.add_row(label, "[red]MISSING[/]" if required else "[yellow]missing[/]", hint)
            if required:
                ok_required = False

    ocr_ok, ocr_msg, ocr_hint = _ocr_status()
    table.add_row("OCR (scanned PDFs)", f"[green]{ocr_msg}[/]" if ocr_ok else f"[yellow]{ocr_msg}[/]", ocr_hint)

    from .search import default_source
    from .zlibrary import executable
    installed = bool(executable())
    table.add_row("Z-Library (optional)", "client installed" if installed else "client absent",
                  "Sign-in checked on search" if installed else "Install heartleo/zlib or import local files")
    try:
        table.add_row("Selected catalog", default_source(), "")
    except ValueError as exc:
        table.add_row("Selected catalog", "invalid setting", str(exc))
        ok_required = False

    br_ok, br_msg, br_hint = _browser_status(launch_browser)
    table.add_row("Browser (Anna’s Archive)", f"[green]{br_msg}[/]" if br_ok else f"[yellow]{br_msg}[/]", br_hint)

    if os.environ.get("ANNAS_KEY"):
        table.add_row("ANNAS_KEY", "[green]set — fast downloads[/]", "")
    else:
        table.add_row("ANNAS_KEY", "[yellow]not set[/]", "optional: export ANNAS_KEY=... for fast, headless downloads")

    from .config import DOWNLOAD_DIR, LIBRARY_DIR

    for name, path in (("Download dir", DOWNLOAD_DIR), ("Library dir", LIBRARY_DIR)):
        try:
            os.makedirs(path, exist_ok=True)
            writable = os.access(path, os.W_OK)
        except OSError:
            writable = False
        table.add_row(name, f"[green]{path}[/]" if writable else f"[red]not writable: {path}[/]", "" if writable else "check permissions")
        ok_required = ok_required and writable

    console.print(table)
    if ok_required:
        console.print("[bold green]Core healthy.[/] Optional rows above list their own install commands.")
        return 0
    console.print("[bold red]Core problems found[/] — fix the red rows above.")
    return 1
