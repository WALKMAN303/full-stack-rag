"""
agent_pipeline.py
-----------------
Orchestrator for the two-agent RAG system.

Flow:
  User question
       ↓
  Agent 1 (SourceLocatorAgent)  — finds relevant source files
       ↓
  Agent 2 (DetailExtractorAgent) — extracts answer with provenance
       ↓
  Structured result with full agent trail
"""

from __future__ import annotations
import time

from agents.source_locator  import SourceLocatorAgent
from agents.detail_extractor import DetailExtractorAgent


class AgentPipeline:
    """
    Wraps Agent 1 + Agent 2 and returns a fully structured result
    that includes the complete agent trail for frontend display.
    """

    def __init__(self, rag_pipeline):
        """
        rag_pipeline: an initialized RAGPipeline instance.
        We reuse its vectorstore, llm, tracker, memory, and db.
        """
        self.rag     = rag_pipeline
        self.agent1  = SourceLocatorAgent(vectorstore=rag_pipeline.vectorstore)
        # Agent 2 gets llm + tracker; memory is injected per-query (thread-aware)
        self.agent2  = DetailExtractorAgent(
            llm     = rag_pipeline.llm,
            tracker = rag_pipeline.tracker,
        )

    def run_stream(self, question: str, user_id: str, memory=None, chroma_filter=None):
        """
        Two-agent pipeline with streaming.

        Yields JSON-lines:
          {"type": "agent1_result", "agent1": {...}}        — after Agent 1 finishes
          {"type": "token",         "text":  "..."}         — LLM tokens from Agent 2
          {"type": "agent2_meta",   ...}                    — Agent 2 metadata
          {"type": "error",         "detail": "..."}
          {"type": "metadata",      "sources": [...], ...}  — final summary line
        """
        import json
        t0 = time.time()

        # ── Agent 1 ───────────────────────────────────────────────────────────
        a1 = self.agent1.run(question, user_id=user_id, chroma_filter=chroma_filter)

        agent1_payload = {
            "sources_found": [
                {"filename": s.filename, "score": s.score,
                 "chunk_count": s.chunk_count, "top_chunk_score": s.top_chunk_score}
                for s in a1.sources
            ],
            "elapsed_sec": a1.elapsed_sec,
        }
        yield json.dumps({"type": "agent1_result", "agent1": agent1_payload}) + "\n"

        if not a1.retrieval_hit:
            msg = "I cannot answer this question based on the provided documents."
            for ch in msg:
                yield json.dumps({"type": "token", "text": ch}) + "\n"
            pt = self.rag.tracker.count(question)
            ct = self.rag.tracker.count(msg)
            yield json.dumps({
                "type":          "metadata",
                "question":      question,
                "answer":        msg,
                "sources":       [],
                "token_usage":   {"prompt_tokens": pt, "completion_tokens": ct,
                                  "total_tokens": pt + ct},
                "elapsed_sec":   round(time.time() - t0, 2),
                "retrieval_hit": False,
                "agent_trail": {
                    "agent1": agent1_payload,
                    "agent2": None,
                },
            }) + "\n"
            return

        # ── Agent 2 (streaming) ───────────────────────────────────────────────
        self.agent2.memory = memory
        a2_meta = None

        for line in self.agent2.run_stream(question, agent1=a1):
            data = json.loads(line)
            if data["type"] == "agent2_meta":
                a2_meta = data
            yield line   # forward tokens and meta to caller

        if not a2_meta:
            yield json.dumps({"type": "error", "detail": "Agent 2 produced no output."}) + "\n"
            return

        if memory:
            memory.add(question=question, answer=a2_meta["answer"])

        agent_trail = {
            "agent1": agent1_payload,
            "agent2": {
                "chunks_used": a2_meta["chunks_used"],
                "provenance":  a2_meta["provenance"],
                "elapsed_sec": a2_meta["elapsed_sec"],
            },
        }

        unique_sources = list({p["source"] for p in a2_meta["provenance"]})
        total_elapsed  = round(time.time() - t0, 2)

        yield json.dumps({
            "type":          "metadata",
            "question":      question,
            "answer":        a2_meta["answer"],
            "mode":          "agent",
            "sources":       unique_sources,
            "token_usage":   a2_meta["token_usage"],
            "elapsed_sec":   total_elapsed,
            "retrieval_hit": True,
            "agent_trail":   agent_trail,
        }) + "\n"


        """
        Execute the two-agent pipeline.

        Args:
            question: user question
            user_id:  string identifier for the user
            memory:   ConversationMemory for the active thread (optional)

        Returns a dict with:
            question, answer, mode, sources, token_usage,
            elapsed_sec, retrieval_hit, agent_trail
        """
    def run(self, question: str, user_id: str, memory=None, chroma_filter=None) -> dict:
        t0 = time.time()

        # ── Agent 1: Source Locator ───────────────────────────────────────────
        print(f"\n{'='*55}")
        print(f"[Agent Pipeline] Question: {question}")
        print(f"{'='*55}")
        a1 = self.agent1.run(question, user_id=user_id, chroma_filter=chroma_filter)

        if not a1.retrieval_hit:
            answer = "I cannot answer this question based on the provided documents."
            pt     = self.rag.tracker.count(question)
            ct     = self.rag.tracker.count(answer)
            return {
                "question":      question,
                "answer":        answer,
                "mode":          "agent",
                "sources":       [],
                "token_usage": {
                    "prompt_tokens":     pt,
                    "completion_tokens": ct,
                    "total_tokens":      pt + ct,
                },
                "elapsed_sec":   round(time.time() - t0, 2),
                "retrieval_hit": False,
                "agent_trail": {
                    "agent1": {
                        "sources_found":  [],
                        "source_scores":  {},
                        "elapsed_sec":    a1.elapsed_sec,
                    },
                    "agent2": None,
                },
            }

        # ── Agent 2: Detail Extractor ─────────────────────────────────────────
        # Inject thread memory into Agent 2 for this query
        self.agent2.memory = memory
        a2 = self.agent2.run(question, agent1=a1)

        # ── Store turn in thread memory ───────────────────────────────────────
        if memory:
            memory.add(question=question, answer=a2.answer)

        # ── Build agent trail for frontend ────────────────────────────────────
        agent_trail = {
            "agent1": {
                "sources_found": [
                    {
                        "filename":        s.filename,
                        "score":           s.score,
                        "chunk_count":     s.chunk_count,
                        "top_chunk_score": s.top_chunk_score,
                    }
                    for s in a1.sources
                ],
                "elapsed_sec": a1.elapsed_sec,
            },
            "agent2": {
                "chunks_used": a2.chunks_used,
                "provenance":  [
                    {
                        "source":      p.source,
                        "page":        p.page,
                        "chunk_index": p.chunk_index,
                        "relevance":   p.relevance,
                        "preview":     p.preview,
                    }
                    for p in a2.provenance
                ],
                "elapsed_sec": a2.elapsed_sec,
            },
        }

        unique_sources = list({p.source for p in a2.provenance})

        total_elapsed = round(time.time() - t0, 2)
        print(f"[Agent Pipeline] Done in {total_elapsed}s | "
              f"tokens: {a2.token_usage['total_tokens']}")

        return {
            "question":      question,
            "answer":        a2.answer,
            "mode":          "agent",
            "sources":       unique_sources,
            "token_usage":   a2.token_usage,
            "elapsed_sec":   total_elapsed,
            "retrieval_hit": True,
            "agent_trail":   agent_trail,
        }