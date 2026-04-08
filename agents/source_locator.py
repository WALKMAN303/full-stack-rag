"""
agents/source_locator.py
------------------------
Agent 1 — Source Locator

Responsibility:
  Given a user question, search the full vector store broadly and
  determine WHICH source documents (PDFs / TXTs) are most relevant.

Output:
  - Ranked list of source filenames
  - Per-source aggregate relevance score
  - All raw chunks retrieved (passed to Agent 2)
  - Elapsed time
"""

from __future__ import annotations
import time
from pathlib import Path
from collections import defaultdict
from dataclasses import dataclass, field


# ── Config ────────────────────────────────────────────────────────────────────
AGENT1_TOP_K        = 40    # Cast a very wide net across all documents
AGENT1_SCORE_THRESH = 0.03  # Low threshold — better to over-retrieve than miss
MAX_SOURCES         = 8     # Allow more sources through to Agent 2
MIN_SOURCE_SCORE    = 0.05  # A source must reach this aggregate to be forwarded


@dataclass
class SourceResult:
    filename:        str
    score:           float          # aggregate relevance (avg of top chunk scores)
    chunk_count:     int            # how many chunks matched from this source
    top_chunk_score: float          # best single chunk score


@dataclass
class Agent1Output:
    sources:         list[SourceResult]        # ranked sources, best first
    all_chunks:      list                      # raw (doc, score) pairs for Agent 2
    source_names:    list[str]                 # just the filenames, ordered
    elapsed_sec:     float
    retrieval_hit:   bool


class SourceLocatorAgent:
    """
    Agent 1 — Source Locator.

    Uses the shared vectorstore to find which documents are relevant
    to the question. Does NOT read content deeply or call the LLM.
    """

    def __init__(self, vectorstore):
        self.vectorstore = vectorstore

    def run(self, question: str, user_id: str, chroma_filter: dict = None) -> Agent1Output:
        t0 = time.time()

        if self.vectorstore is None:
            return Agent1Output(
                sources=[], all_chunks=[], source_names=[],
                elapsed_sec=0.0, retrieval_hit=False
            )

        # Use chroma_filter if provided (RBAC), otherwise fall back to user_id filter
        active_filter = chroma_filter if chroma_filter is not None else {"user_id": user_id}

        # ── Step 1: Broad retrieval across all sources ────────────────────────
        raw_results = self.vectorstore.similarity_search_with_relevance_scores(
            question, k=AGENT1_TOP_K, score_threshold=AGENT1_SCORE_THRESH, filter=active_filter
        )

        if not raw_results:
            return Agent1Output(
                sources=[], all_chunks=[], source_names=[],
                elapsed_sec=round(time.time() - t0, 2), retrieval_hit=False
            )

        # ── Step 2: Group chunks by source filename ───────────────────────────
        source_chunks: dict[str, list[float]] = defaultdict(list)
        for doc, score in raw_results:
            filename = Path(doc.metadata.get("source", "unknown")).name
            source_chunks[filename].append(score)

        # ── Step 3: Score each source ─────────────────────────────────────────
        source_results: list[SourceResult] = []
        for filename, scores in source_chunks.items():
            scores_sorted = sorted(scores, reverse=True)
            top3_avg = sum(scores_sorted[:3]) / min(3, len(scores_sorted))
            # Balanced score: 50% average of top-3 + 30% best chunk + 20% coverage bonus
            coverage_bonus = min(len(scores) / AGENT1_TOP_K, 0.2)
            aggregate = 0.5 * top3_avg + 0.3 * scores_sorted[0] + 0.2 * coverage_bonus
            # Skip sources that are clearly irrelevant
            if aggregate < MIN_SOURCE_SCORE:
                continue
            source_results.append(SourceResult(
                filename        = filename,
                score           = round(aggregate, 4),
                chunk_count     = len(scores),
                top_chunk_score = round(scores_sorted[0], 4),
            ))

        # ── Step 4: Rank sources best → worst, cap at MAX_SOURCES ────────────
        source_results.sort(key=lambda s: s.score, reverse=True)
        source_results = source_results[:MAX_SOURCES]
        source_names   = [s.filename for s in source_results]

        print(f"[Agent 1] Found {len(source_results)} relevant source(s): "
              f"{[(s.filename, s.score) for s in source_results]}")

        return Agent1Output(
            sources       = source_results,
            all_chunks    = raw_results,       # forward ALL chunks to Agent 2
            source_names  = source_names,
            elapsed_sec   = round(time.time() - t0, 2),
            retrieval_hit = True,
        )