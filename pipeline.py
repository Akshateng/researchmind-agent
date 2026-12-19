"""Topic-to-report research pipeline for ResearchMind."""

from __future__ import annotations

import json
import logging
import time
import re
from typing import Any, Callable

from groq import APIError, RateLimitError, APIConnectionError
from agents import critic_chain, writer_chain
from tools import discover_papers, papers_to_markdown

ProgressCallback = Callable[[str, dict[str, Any]], None]


def _repair_malformed_tables(markdown: str) -> str:
    """Convert malformed one-line LLM tables into readable Markdown paragraphs.

    The report UI does not use table syntax, and models occasionally collapse an
    entire table onto one line.  Retain the contents while removing the pipe
    separators and divider rows.
    """
    repaired_lines: list[str] = []
    lines = markdown.splitlines()
    for line in lines:
        if line.count("|") < 2:
            repaired_lines.append(line)
            continue
        cells = [cell.strip() for cell in re.split(r"\|+", line) if cell.strip()]
        cells = [cell for cell in cells if not re.fullmatch(r":?-{3,}:?", cell)]
        cells = [cell for cell in cells if cell.casefold() not in {"evidence", "core insight"}]
        for cell in cells:
            repaired_lines.extend([cell, ""])
    return "\n".join(repaired_lines).strip()


def _paper_evidence(papers: list[dict[str, Any]]) -> str:
    """Prepare a compact, numbered evidence packet for the report-writing agent."""
    entries = []
    for number, paper in enumerate(papers, start=1):
        entries.append([number, paper["title"][:240], paper["authors"][:3],
                        paper["year"], paper["venue"][:100], paper["url"],
                        paper["abstract"][:7200 // len(papers)] or "Metadata only"])
    return ("Columns: citation number, title, first authors, year, venue, URL, abstract excerpt.\n"
            + json.dumps(entries, ensure_ascii=False, separators=(",", ":")))


def review_report(topic, papers, report):
    # Keep source numbers aligned with the writer. Full references are in the report.
    evidence = [
        [i, p["title"][:160], p["year"], p["abstract"][:3600 // len(papers)]]
        for i, p in enumerate(papers, 1)
    ]
    inputs = {"topic": topic, "report": report,
              "research": json.dumps(evidence, ensure_ascii=False)}
    return _invoke(critic_chain, inputs)


def _invoke(chain, inputs):
    """Retry once, respecting Groq's token window without multiplying SDK retries."""
    for attempt in range(2):
        try:
            return chain.invoke(inputs)
        except APIError as exc:
            status = getattr(exc, "status_code", None)
            logging.warning("Groq attempt %d failed (%s, status %s)",
                            attempt + 1, type(exc).__name__, status)
            if attempt:
                raise
            if isinstance(exc, RateLimitError):
                try:
                    delay = float(exc.response.headers.get("retry-after", "20"))
                except ValueError:
                    delay = 20
                if not 0 <= delay <= 60:
                    raise
                time.sleep(delay + 1)
            elif isinstance(exc, APIConnectionError) or (status and status >= 500):
                time.sleep(2)
            else:
                raise


def run_research_pipeline(topic: str, max_papers: int = 10,
                          progress: ProgressCallback | None = None) -> dict[str, Any]:
    """Discover papers, create a cited report, then critique its evidence use.

    ``progress`` is optional so the CLI and Streamlit UI can show the same stages.
    """
    topic = topic.strip()
    if not topic:
        raise ValueError("Please enter a research topic.")

    state: dict[str, Any] = {"topic": topic}
    papers = discover_papers(topic, max_papers)
    state["papers"] = papers
    state["search_results"] = papers_to_markdown(papers)
    if progress:
        progress("search", state)

    state["research_evidence"] = _paper_evidence(papers)
    state["scraped_content"] = (
        "Paper abstracts and index snippets were used as the evidence packet. "
        "Full text was not scraped or used to bypass publisher access controls."
    )
    if progress:
        progress("reader", state)

    if not papers:
        state["report"] = (
            f"# Research Report: {topic}\n\n"
            "## Introduction\nNo scholarly records were retrieved. Refine the topic and try again."
        )
        state["feedback"] = "Report not scored because no evidence records were available."
        if progress:
            progress("writer", state)
            progress("critic", state)
        return state

    generated_report = _invoke(writer_chain, {"topic": topic, "research": state["research_evidence"]})
    state["report"] = _repair_malformed_tables(generated_report)
    if progress:
        progress("writer", state)

    try:
        state["feedback"] = review_report(topic, papers, state["report"])
    except RateLimitError:
        state["feedback"] = "The AI review reached its usage limit. Your report is complete but has not been scored."
    except APIError:
        state["feedback"] = "The AI review is temporarily unavailable. The report has not been scored."
    if progress:
        progress("critic", state)
    return state


if __name__ == "__main__":
    requested_topic = input("\nEnter a research topic: ")

    def print_progress(step: str, state: dict[str, Any]) -> None:
        labels = {
            "search": "Scholarly discovery complete",
            "reader": "Evidence packet prepared",
            "writer": "Structured report drafted",
            "critic": "Evidence review complete",
        }
        print(f"\n{'=' * 60}\n{labels[step]}\n{'=' * 60}")
        if step == "search":
            print(state["search_results"])
        elif step == "writer":
            print(state["report"])
        elif step == "critic":
            print(state["feedback"])

    run_research_pipeline(requested_topic, progress=print_progress)
