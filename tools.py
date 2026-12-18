"""Scholarly-search tools used by ResearchMind."""

from __future__ import annotations

import html
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from typing import Any
from urllib.parse import quote, urlsplit

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from langchain.tools import tool

load_dotenv()

USER_AGENT = "ResearchMind/1.0 (scholarly research assistant)"
REQUEST_TIMEOUT = 12


def _request_json(url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT,
                            headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    response.raise_for_status()
    return response.json()


def _clean_text(value: str | None, limit: int = 1_400) -> str:
    if not value:
        return ""
    text = BeautifulSoup(html.unescape(value), "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text)[:limit]


def _openalex_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    if not inverted_index:
        return ""
    last_position = max((max(positions) for positions in inverted_index.values() if positions), default=-1)
    words = [""] * (last_position + 1)
    for word, positions in inverted_index.items():
        for position in positions:
            if position < len(words):
                words[position] = word
    return _clean_text(" ".join(words))


def _normalise_doi(doi: str | None) -> str:
    return (doi or "").replace("https://doi.org/", "").replace("http://doi.org/", "").lower().strip()


def _paper_key(paper: dict[str, Any]) -> str:
    doi = _normalise_doi(paper.get("doi"))
    return f"doi:{doi}" if doi else "".join(c for c in paper["title"].casefold() if c.isalnum())


def _paper(*, title: str, authors: list[str] | None = None, year: int | str | None = None,
           venue: str | None = None, url: str | None = None, doi: str | None = None,
           abstract: str | None = None, citations: int | None = None,
           source: str) -> dict[str, Any] | None:
    title = _clean_text(title, 500)
    if not title:
        return None
    doi = _normalise_doi(doi)
    canonical_url = url or (f"https://doi.org/{doi}" if doi else "")
    if not re.match(r"^https?://[^/\s]+", canonical_url, re.I):
        return None
    return {"title": title, "authors": authors or [],
            "year": int(year) if str(year or "").isdigit() else None,
            "venue": _clean_text(venue, 250), "url": canonical_url,
            "doi": doi or None, "abstract": _clean_text(abstract),
            "citation_count": citations or 0, "source": source}


def _semantic_scholar(topic: str, limit: int) -> list[dict[str, Any]]:
    payload = _request_json("https://api.semanticscholar.org/graph/v1/paper/search", {
        "query": topic, "limit": limit,
        "fields": "title,abstract,year,authors,venue,url,externalIds,citationCount,openAccessPdf"})
    papers = []
    for item in payload.get("data", []):
        ids = item.get("externalIds") or {}
        parsed = _paper(title=item.get("title", ""),
            authors=[author.get("name", "") for author in item.get("authors") or []],
            year=item.get("year"), venue=item.get("venue"),
            url=item.get("url") or (item.get("openAccessPdf") or {}).get("url"),
            doi=ids.get("DOI"), abstract=item.get("abstract"),
            citations=item.get("citationCount"), source="Semantic Scholar")
        if parsed:
            papers.append(parsed)
    return papers


def _openalex(topic: str, limit: int) -> list[dict[str, Any]]:
    payload = _request_json("https://api.openalex.org/works", {
        "search": topic, "per-page": limit,
        "select": "title,authorships,publication_year,primary_location,doi,abstract_inverted_index,cited_by_count"})
    papers = []
    for item in payload.get("results", []):
        location = item.get("primary_location") or {}
        venue = (location.get("source") or {}).get("display_name")
        parsed = _paper(title=item.get("title", ""),
            authors=[(entry.get("author") or {}).get("display_name", "") for entry in item.get("authorships") or []],
            year=item.get("publication_year"), venue=venue,
            url=location.get("landing_page_url"), doi=item.get("doi"),
            abstract=_openalex_abstract(item.get("abstract_inverted_index")),
            citations=item.get("cited_by_count"), source="OpenAlex")
        if parsed:
            papers.append(parsed)
    return papers


def _crossref(topic: str, limit: int) -> list[dict[str, Any]]:
    payload = _request_json("https://api.crossref.org/works", {
        "query.bibliographic": topic, "rows": limit,
        "select": "title,author,published-print,published-online,container-title,URL,DOI,abstract,is-referenced-by-count,type"})
    papers = []
    for item in payload.get("message", {}).get("items", []):
        if item.get("type") not in {"journal-article", "proceedings-article", "posted-content"}:
            continue
        dates = item.get("published-print") or item.get("published-online") or {}
        parts = dates.get("date-parts") or [[]]
        year = parts[0][0] if parts and parts[0] else None
        parsed = _paper(title=(item.get("title") or [""])[0],
            authors=[" ".join(filter(None, [author.get("given"), author.get("family")])) for author in item.get("author") or []],
            year=year, venue=(item.get("container-title") or [""])[0], url=item.get("URL"),
            doi=item.get("DOI"), abstract=item.get("abstract"),
            citations=item.get("is-referenced-by-count"), source="Crossref")
        if parsed:
            papers.append(parsed)
    return papers


def _citation_tags(url: str) -> dict[str, Any]:
    """Read public Highwire/Google Scholar citation metadata from a paper page."""
    response = requests.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=False, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    values: dict[str, list[str]] = {}
    for tag in soup.find_all("meta"):
        key = (tag.get("name") or tag.get("property") or "").lower()
        value = tag.get("content")
        if key.startswith("citation_") and value:
            values.setdefault(key, []).append(_clean_text(value, 500))
    date = (values.get("citation_publication_date") or [""])[0]
    year_match = re.search(r"\b(19|20)\d{2}\b", date)
    return {
        "title": (values.get("citation_title") or [""])[0],
        "authors": values.get("citation_author") or [],
        "year": int(year_match.group()) if year_match else None,
        "venue": (values.get("citation_journal_title") or values.get("citation_conference_title") or [""])[0],
        "doi": (values.get("citation_doi") or [""])[0],
    }


def _crossref_doi_metadata(doi: str) -> dict[str, Any]:
    """Resolve missing citation fields through Crossref's DOI record."""
    payload = _request_json(f"https://api.crossref.org/works/{quote(_normalise_doi(doi), safe='')}")
    item = payload.get("message", {})
    dates = item.get("published-print") or item.get("published-online") or {}
    parts = dates.get("date-parts") or [[]]
    year = parts[0][0] if parts and parts[0] else None
    return {
        "title": (item.get("title") or [""])[0],
        "authors": [" ".join(filter(None, [author.get("given"), author.get("family")]))
                    for author in item.get("author") or []],
        "year": year,
        "venue": (item.get("container-title") or [""])[0],
        "doi": item.get("DOI") or doi,
    }


def _is_paper_landing_page(title: str, url: str) -> bool:
    """Exclude author/profile/search links returned alongside real paper pages."""
    text = f"{title} {url}".lower()
    if urlsplit(url).hostname not in {"ieeexplore.ieee.org", "dl.acm.org"}:
        return False
    return not ("author details" in text or "/author/" in text or "/authors/" in text)


def _title_tokens(title: str) -> set[str]:
    """Normalise truncated publisher/search titles for scholarly-index matching."""
    title = re.sub(r"\bIEEE\s+(conference\s+)?publication\b", "", title, flags=re.IGNORECASE)
    return set(re.sub(r"[^a-z0-9]+", " ", title.lower()).split())


def _title_match_score(left: str, right: str) -> float:
    left_tokens, right_tokens = _title_tokens(left), _title_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    shared = len(left_tokens & right_tokens)
    # Search snippets may be shortened with an ellipsis, so compare containment
    # as well as overlap. The caller applies a conservative threshold.
    return max(shared / min(len(left_tokens), len(right_tokens)), shared / len(left_tokens | right_tokens))


@lru_cache(maxsize=100)
def _metadata_from_title(title: str) -> dict[str, Any]:
    """Recover authors from public scholarly indexes when publisher HTML omits them."""
    candidates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(fetcher, title, 5) for fetcher in (_semantic_scholar, _crossref, _openalex)]
        for future in futures:
            try:
                candidates.extend(future.result())
            except (requests.RequestException, ValueError, KeyError):
                continue
    if not candidates:
        return {}
    best = max(candidates, key=lambda candidate: _title_match_score(title, candidate["title"]))
    if not best["authors"] or _title_match_score(title, best["title"]) < 0.70:
        return {}
    return {field: best[field] for field in ("authors", "year", "venue", "doi")}


def _enrich_library_paper(paper: dict[str, Any]) -> dict[str, Any]:
    """Fill in author/year/venue data missing from a Tavily publisher result."""
    try:
        page_data = _citation_tags(paper["url"])
        doi = _normalise_doi(page_data.get("doi") or paper.get("doi"))
        resolved = _crossref_doi_metadata(doi) if doi else {}
        for field in ("title", "authors", "year", "venue", "doi"):
            if not paper.get(field):
                paper[field] = resolved.get(field) or page_data.get(field) or paper.get(field)
        if paper.get("doi") and not paper["url"].startswith("http"):
            paper["url"] = f"https://doi.org/{paper['doi']}"
    except requests.RequestException:
        # Keep the discovery result if publisher metadata is temporarily unavailable.
        pass
    if not paper.get("authors"):
        recovered = _metadata_from_title(paper["title"])
        for field, value in recovered.items():
            if not paper.get(field) and value:
                paper[field] = value
    return paper


def _library_results(topic: str) -> list[dict[str, Any]]:
    """Discover IEEE/ACM landing pages without scraping paywalled full text."""
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return []
    try:
        from tavily import TavilyClient
        client = TavilyClient(api_key=api_key)
        def search_library(label: str, domain: str) -> list[dict[str, Any]]:
            try:
                response = client.search(query=topic, include_domains=[domain], max_results=4, search_depth="advanced")
            except Exception:
                return []
            papers = []
            for result in response.get("results", []):
                title = result.get("title", "")
                url = result.get("url", "")
                if not _is_paper_landing_page(title, url):
                    continue
                parsed = _paper(title=title, url=url,
                    abstract=result.get("content"), source=label)
                if parsed:
                    papers.append(parsed)
            return papers

        with ThreadPoolExecutor(max_workers=2) as executor:
            searches = [executor.submit(search_library, label, domain) for label, domain in (
                ("IEEE Xplore", "ieeexplore.ieee.org"), ("ACM Digital Library", "dl.acm.org")
            )]
            papers = [paper for future in searches for paper in future.result()]
        with ThreadPoolExecutor(max_workers=8) as executor:
            return list(executor.map(_enrich_library_paper, papers))
    except Exception:
        return []

#main function to discover scholarly papers based on a topic
def discover_papers(topic: str, max_results: int = 10) -> list[dict[str, Any]]:
    """Find and rank scholarly papers rather than treating arbitrary web pages as evidence."""
    topic = topic.strip()
    if not topic:
        raise ValueError("A research topic is required.")
    limit = max(5, min(max_results, 30))
    candidates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(fetcher, topic, limit) for fetcher in (_semantic_scholar, _openalex, _crossref)]
        library_future = executor.submit(_library_results, topic)
        for future in futures:
            try:
                candidates.extend(future.result())
            except (requests.RequestException, ValueError, KeyError):
                continue
        candidates.extend(library_future.result())
    
    #remove duplicates and keep the best quality paper for each unique key
    deduplicated: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        key = _paper_key(candidate)
        current = deduplicated.get(key)
        new_quality = (bool(candidate["authors"]), bool(candidate["abstract"]), bool(candidate["doi"]), candidate["citation_count"])
        old_quality = (bool(current["authors"]), bool(current["abstract"]), bool(current["doi"]), current["citation_count"]) if current else ()
        if not current or new_quality > old_quality:
            deduplicated[key] = candidate

    # Never let an incomplete publisher snippet displace a properly attributed
    # scholarly record. Keep incomplete records only as a last-resort fallback.
    attributed_records = [paper for paper in deduplicated.values() if paper["authors"]]
    records_to_rank = attributed_records or list(deduplicated.values())

    def ranking_key(paper: dict[str, Any]) -> tuple[int, int, int, int, int]:
        verified_publisher = int(
            paper["source"] in {"IEEE Xplore", "ACM Digital Library"} and bool(paper["authors"])
        )
        return (verified_publisher, int(bool(paper["authors"])), int(bool(paper["abstract"])),
                paper["citation_count"], paper["year"] or 0)
    return sorted(records_to_rank, key=ranking_key, reverse=True)[:limit]


def papers_to_markdown(papers: list[dict[str, Any]]) -> str:
    if not papers:
        return "No papers were found. Try a more specific topic or check your network connection."
    rows = []
    for index, paper in enumerate(papers, start=1):
        authors = ", ".join(filter(None, paper["authors"][:4])) or "Authors unavailable"
        if len(paper["authors"]) > 4:
            authors += " et al."
        venue = f" — {paper['venue']}" if paper["venue"] else ""
        year = str(paper["year"]) if paper["year"] else "n.d."
        rows.append(
            f"{index}. [{paper['title']}]({paper['url']})  \n"
            f"   {authors} ({year}){venue}. *Discovered via {paper['source']}.*"
        )
    return "\n\n".join(rows)


@tool
def search_research_papers(topic: str, max_results: int = 10) -> str:
    """Find research papers via scholarly indexes, IEEE Xplore, and ACM Digital Library."""
    return json.dumps(discover_papers(topic, max_results), ensure_ascii=False, indent=2)


@tool
def scrape_url(url: str) -> str:
    """Fetch a public paper landing page only; it does not bypass paywalls."""
    try:
        response = requests.get(url, timeout=REQUEST_TIMEOUT, allow_redirects=False, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()
        return soup.get_text(separator=" ", strip=True)[:3_000]
    except requests.RequestException as exc:
        return f"Could not retrieve the public landing page: {exc}"
