"""Topic-to-report research pipeline for ResearchMind."""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from groq import APIError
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
        entries.append({
            "id": number,
            "title": paper["title"],
            "authors": paper["authors"][:6],
            "year": paper["year"],
            "venue": paper["venue"],
            "url": paper["url"],
            "doi": paper["doi"],
            "abstract_or_index_snippet": paper["abstract"][:9000 // len(papers)] or "No abstract available; cite bibliographic metadata only.",
            "source_index": paper["source"],
        })
    return json.dumps(entries, ensure_ascii=False)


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

    generated_report = writer_chain.invoke({"topic": topic, "research": state["research_evidence"]})
    state["report"] = _repair_malformed_tables(generated_report)
    if progress:
        progress("writer", state)

    try:
        state["feedback"] = critic_chain.invoke({
            "topic": topic,
            "research": state["research_evidence"],
            "report": state["report"],
        })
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
