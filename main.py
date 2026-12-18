#!/usr/bin/env python3
"""BookFinder - Search and download research books from research catalogs."""

import argparse
from pathlib import Path
import sys

from bookfinder_general.catalogs import CATALOGS
from bookfinder_general.intake import import_file

from bookfinder_general.cli import console, do_download, main, print_banner, print_results_table
from bookfinder_general.search import default_source, search


def quick_search(query: str, lang: str = "", ext: str = "", source: str = "", page: int = 1):
    """Run a quick search from the command line without the interactive menu."""
    print_banner()
    console.print(f"\n[dim]Searching for:[/] [bold]{query}[/]...")

    try:
        results, mirror = search(query=query, lang=lang, ext=ext, source=source or default_source(), page=page)
    except (ValueError, ConnectionError) as e:
        console.print(f"[red]Connection error: {e}[/]")
        sys.exit(1)
    finally:
        pass  # Browser cleanup handled by atexit or main

    if not results:
        console.print("[yellow]No results found.[/]")
        sys.exit(0)

    console.print(f"\n[green]Found {len(results)} results[/] (via {mirror})\n")
    print_results_table(results)

    from rich.prompt import Confirm
    if mirror not in CATALOGS and Confirm.ask("\nDownload any of these?", default=False):
        do_download(results, mirror)

    from bookfinder_general.browser import close_browser
    close_browser()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="BookFinder - Search & download research books")
    parser.add_argument("query", nargs="*", help="Search query (skip interactive menu)")
    parser.add_argument("--lang", default="", help="Language filter (e.g. en, de, fr)")
    parser.add_argument("--ext", default="", help="File extension filter (e.g. pdf, epub)")

    parser.add_argument("--source", choices=[*CATALOGS, "annas", "zlibrary", "local"])
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--import-file", type=Path, help="Index a PDF or EPUB from this computer")
    args = parser.parse_args()

    if args.import_file:
        if args.query or args.source not in (None, "local", "zlibrary"):
            parser.error("Import a file by itself with source local or zlibrary.")
        try:
            result = import_file(args.import_file.expanduser(), source=args.source or "local")
            console.print(result["status"], result["book_id"], result.get("warning", ""), markup=False)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
    elif args.query:
        quick_search(" ".join(args.query), lang=args.lang, ext=args.ext, source=args.source or "", page=args.page)
    else:
        main()
