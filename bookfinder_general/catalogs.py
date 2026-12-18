"""Account-free discovery. Return catalog records and stable links, never file claims."""

from __future__ import annotations

import re
from urllib.parse import quote

import requests

from .search import SearchResult, _rank_by_relevance

CATALOGS = {"openlibrary": "Open Library", "crossref": "Crossref"}
_AGENT = "Bookfinder-General/0.4.0 (+https://github.com/lerugray/bookfinder-general)"


def _get(url, params):
    try:
        response = requests.get(
            url, params=params, headers={"User-Agent": _AGENT}, timeout=18
        )
        if response.status_code == 429:
            raise ConnectionError("Catalog rate limit reached. Try again later.")
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError):
        raise ConnectionError(
            "The catalog did not respond. Check the connection or try again later."
        ) from None


def _first(values):
    return values[0] if isinstance(values, list) and values else ""


def discover(source: str, query: str, page: int) -> list[SearchResult]:
    if not query.strip() or not 1 <= page <= 500:
        raise ValueError("Enter a title or topic and a page between 1 and 500.")
    if source == "openlibrary":
        response = _get(
            "https://openlibrary.org/search.json",
            {
                "q": query,
                "limit": 20,
                "page": page,
                "fields": "key,title,author_name,first_publish_year",
            },
        )
        entries = response.get("docs") if isinstance(response, dict) else None
    else:
        response = _get(
            "https://api.crossref.org/works",
            {
                "query.bibliographic": query,
                "filter": "type:journal-article",
                "rows": 20,
                "offset": (page - 1) * 20,
                "select": "title,author,DOI,published,container-title",
            },
        )
        message = response.get("message") if isinstance(response, dict) else None
        entries = message.get("items") if isinstance(message, dict) else None
    if not isinstance(entries, list):
        raise ConnectionError("The catalog returned an unreadable result list.")
    results = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if source == "openlibrary":
            ref = entry.get("key", "")
            if not isinstance(ref, str) or not re.fullmatch(r"/works/OL[0-9]+W", ref):
                continue
            url = "https://openlibrary.org" + ref
            title = entry.get("title")
            authors = entry.get("author_name") or []
            year = entry.get("first_publish_year")
            journal = ""
        else:
            ref = entry.get("DOI", "")
            if not isinstance(ref, str) or not re.fullmatch(r"10\.[0-9]{4,9}/\S+", ref):
                continue
            url = "https://doi.org/" + quote(ref, safe="/")
            title = _first(entry.get("title"))
            authors = [
                " ".join(filter(None, (a.get("given"), a.get("family"))))
                or a.get("name")
                for a in entry.get("author") or []
                if isinstance(a, dict)
            ]
            year = _first(_first((entry.get("published") or {}).get("date-parts")))
            journal = _first(entry.get("container-title"))
        if not isinstance(title, str) or not title.strip():
            continue
        results.append(
            SearchResult(
                title=title,
                author=", ".join(str(a) for a in authors if a),
                publisher=journal,
                year=str(year or ""),
                language="",
                extension="",
                filesize="",
                md5="",
                url=url,
                source=source,
                source_id=ref,
            )
        )
    # Open Library ranks translated and alternate edition titles we do not
    # receive in the work-level record (e.g. On War appears as Vom Kriege).
    return results if source == "openlibrary" else _rank_by_relevance(results, query)
