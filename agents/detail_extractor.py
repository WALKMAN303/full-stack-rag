"""
agents/detail_extractor.py
--------------------------
Agent 2 — Detail Extractor

Responsibility:
  Given the question AND the sources identified by Agent 1,
  extract the exact answer with full provenance:
    - Which file
    - Which page (if PDF)
    - Which chunk index within that source
    - Relevance score of that chunk
    - A short preview of the exact passage used
"""

from __future__ import annotations
import time
from pathlib import Path
from dataclasses import dataclass, field

from agents.source_locator import Agent1Output


# ── Config ─────────────────────────────────────────────────────────────────────
AGENT2_TOP_K        = 12     # More chunks = richer context for the LLM
PREVIEW_LENGTH      = 180    # Characters to show in provenance preview
MIN_ANSWER_SCORE    = 0.03   # Match Agent 1's threshold — don't silently drop chunks


@dataclass
class ProvenanceEntry:
    source:      str
    page:        str
    chunk_index: int
    relevance:   float
    preview:     str


@dataclass
class Agent2Output:
    answer:      str
    provenance:  list[ProvenanceEntry]
    token_usage: dict
    elapsed_sec: float
    chunks_used: int


class DetailExtractorAgent:
    """
    Agent 2 — Detail Extractor.

    Filters Agent 1's chunks to only the relevant sources,
    picks the best scoring chunks, synthesizes ONE cohesive
    paragraph answer, and returns full provenance.
    """

    def __init__(self, llm, tracker, memory=None):
        self.llm     = llm
        self.tracker = tracker
        self.memory  = memory

    def run(self, question: str, agent1: Agent1Output) -> Agent2Output:
        t0 = time.time()

        # ── Step 1: Filter to approved sources only ────────────────────────────
        approved = set(agent1.source_names)
        filtered = [
            (doc, score)
            for doc, score in agent1.all_chunks
            if Path(doc.metadata.get("source", "unknown")).name in approved
            and score >= MIN_ANSWER_SCORE
        ]

        # Sort by score descending, take top K — but ensure balanced source coverage:
        # give each source at least 1 slot, then fill remaining by score.
        filtered.sort(key=lambda x: x[1], reverse=True)
        approved_list = list(approved)
        slots_per_source = max(1, AGENT2_TOP_K // max(len(approved_list), 1))

        # Guaranteed slots: best chunk(s) per source
        selected_map: dict[str, list] = {s: [] for s in approved_list}
        remainder = []
        for doc, score in filtered:
            src = Path(doc.metadata.get("source", "unknown")).name
            if src in selected_map and len(selected_map[src]) < slots_per_source:
                selected_map[src].append((doc, score))
            else:
                remainder.append((doc, score))

        selected = [item for items in selected_map.values() for item in items]
        # Fill remaining slots from the highest-scoring leftover chunks
        remaining_slots = AGENT2_TOP_K - len(selected)
        selected += remainder[:remaining_slots]
        selected.sort(key=lambda x: x[1], reverse=True)

        print(f"[Agent 2] Using {len(selected)} chunk(s) from "
              f"{len(approved)} source(s).")

        # ── Step 2: Build provenance entries ───────────────────────────────────
        provenance: list[ProvenanceEntry] = []
        for idx, (doc, score) in enumerate(selected):
            source   = Path(doc.metadata.get("source", "unknown")).name
            page_raw = doc.metadata.get("page", None)
            page     = str(int(page_raw) + 1) if page_raw is not None else "N/A"
            preview  = doc.page_content.strip()[:PREVIEW_LENGTH]
            if len(doc.page_content.strip()) > PREVIEW_LENGTH:
                preview += "..."
            provenance.append(ProvenanceEntry(
                source      = source,
                page        = page,
                chunk_index = idx + 1,
                relevance   = round(score, 4),
                preview     = preview,
            ))

        # ── Step 3: Build context block (full text, not just preview) ──────────
        context_parts = []
        for p in provenance:
            page_str = f", Page {p.page}" if p.page != "N/A" else ""
            full_text = selected[p.chunk_index - 1][0].page_content.strip()
            context_parts.append(
                f"[Chunk {p.chunk_index} | {p.source}{page_str} | "
                f"relevance: {p.relevance}]\n{full_text}"
            )
        context = "\n\n---\n\n".join(context_parts)

        # ── Step 4: Inject conversation history ────────────────────────────────
        history_section = ""
        if self.memory:
            block = self.memory.build_history_block()
            if block:
                history_section = f"{block}\n\n"

        # ── Step 5: Build synthesis prompt ─────────────────────────────────────
        # Key fixes:
        # - Explicitly say "synthesize ONE paragraph"
        # - Explicitly ban bullet points / lists
        # - Tell model which chunk is most relevant (highest score)
        # - Only refuse if truly zero relevant info
        best_chunk = provenance[0] if provenance else None
        best_hint  = (
            f"The most relevant passage is Chunk #1 from "
            f"{best_chunk.source} (Page {best_chunk.page}, "
            f"relevance {best_chunk.relevance}).\n"
            if best_chunk else ""
        )

        prompt = (
            f"You are a document assistant. Your job is to synthesize "
            f"a single, fluent paragraph answer from the context chunks below.\n\n"
            f"STRICT RULES:\n"
            f"1. Write ONE cohesive paragraph. Do NOT use bullet points, "
            f"numbered lists, or headings.\n"
            f"2. Base your answer only on the context chunks provided.\n"
            f"3. Prefer information from the highest-relevance chunks.\n"
            f"4. {best_hint}"
            f"5. Only if the context contains absolutely no information "
            f"relevant to the question, respond with exactly: "
            f"\"I cannot answer this question based on the provided documents.\"\n"
            f"6. End your answer by citing the source file and page "
            f"(e.g. 'Source: filename.pdf, Page 5').\n"
            f"7. Do NOT use Markdown formatting or asterisks like **bold** or *italics*. Answer in plain text.\n\n"
            f"=== CONTEXT CHUNKS ===\n{context}\n\n"
            f"{history_section}"
            f"=== QUESTION ===\n{question}\n\n"
            f"=== ANSWER (one paragraph, no lists) ===\n"
        )

        # ── Step 6: Call LLM ───────────────────────────────────────────────────
        prompt_tokens = self.tracker.count(prompt)
        raw_answer    = self.llm.invoke(prompt).strip()
        comp_tokens   = self.tracker.count(raw_answer)

        # ── Step 7: Post-process — collapse any accidental lists ───────────────
        answer = self._flatten_to_paragraph(raw_answer)

        print(f"[Agent 2] Done. Tokens: prompt={prompt_tokens}, "
              f"completion={comp_tokens}")

        return Agent2Output(
            answer      = answer,
            provenance  = provenance,
            token_usage = {
                "prompt_tokens":     prompt_tokens,
                "completion_tokens": comp_tokens,
                "total_tokens":      prompt_tokens + comp_tokens,
            },
            elapsed_sec = round(time.time() - t0, 2),
            chunks_used = len(selected),
        )

    def run_stream(self, question: str, agent1: Agent1Output):
        """
        Like run(), but streams tokens via a generator.
        Yields dicts (token | metadata | error) — same protocol as
        RAGPipeline.query_stream().
        """
        import json
        t0 = time.time()

        approved = set(agent1.source_names)
        filtered = [
            (doc, score)
            for doc, score in agent1.all_chunks
            if Path(doc.metadata.get("source", "unknown")).name in approved
            and score >= MIN_ANSWER_SCORE
        ]
        filtered.sort(key=lambda x: x[1], reverse=True)
        approved_list = list(approved)
        slots_per_source = max(1, AGENT2_TOP_K // max(len(approved_list), 1))

        selected_map: dict[str, list] = {s: [] for s in approved_list}
        remainder = []
        for doc, score in filtered:
            src = Path(doc.metadata.get("source", "unknown")).name
            if src in selected_map and len(selected_map[src]) < slots_per_source:
                selected_map[src].append((doc, score))
            else:
                remainder.append((doc, score))

        selected = [item for items in selected_map.values() for item in items]
        remaining_slots = AGENT2_TOP_K - len(selected)
        selected += remainder[:remaining_slots]
        selected.sort(key=lambda x: x[1], reverse=True)

        if not selected:
            msg = "I cannot answer this question based on the provided documents."
            for ch in msg:
                yield json.dumps({"type": "token", "text": ch}) + "\n"
            pt = self.tracker.count(question)
            ct = self.tracker.count(msg)
            yield json.dumps({
                "type":        "agent2_meta",
                "answer":      msg,
                "provenance":  [],
                "token_usage": {"prompt_tokens": pt, "completion_tokens": ct,
                                "total_tokens": pt + ct},
                "elapsed_sec": round(time.time() - t0, 2),
                "chunks_used": 0,
            }) + "\n"
            return

        # Build provenance
        provenance = []
        for idx, (doc, score) in enumerate(selected):
            source   = Path(doc.metadata.get("source", "unknown")).name
            page_raw = doc.metadata.get("page", None)
            page     = str(int(page_raw) + 1) if page_raw is not None else "N/A"
            preview  = doc.page_content.strip()[:PREVIEW_LENGTH]
            if len(doc.page_content.strip()) > PREVIEW_LENGTH:
                preview += "..."
            provenance.append(ProvenanceEntry(
                source=source, page=page,
                chunk_index=idx + 1, relevance=round(score, 4), preview=preview,
            ))

        context_parts = []
        for p in provenance:
            page_str = f", Page {p.page}" if p.page != "N/A" else ""
            full_text = selected[p.chunk_index - 1][0].page_content.strip()
            context_parts.append(
                f"[Chunk {p.chunk_index} | {p.source}{page_str} | "
                f"relevance: {p.relevance}]\n{full_text}"
            )
        context = "\n\n---\n\n".join(context_parts)

        history_section = ""
        if self.memory:
            block = self.memory.build_history_block()
            if block:
                history_section = f"{block}\n\n"

        best_chunk = provenance[0] if provenance else None
        best_hint  = (
            f"The most relevant passage is Chunk #1 from "
            f"{best_chunk.source} (Page {best_chunk.page}, "
            f"relevance {best_chunk.relevance}).\n"
            if best_chunk else ""
        )

        prompt = (
            f"You are a document assistant. Your job is to synthesize "
            f"a single, fluent paragraph answer from the context chunks below.\n\n"
            f"STRICT RULES:\n"
            f"1. Write ONE cohesive paragraph. Do NOT use bullet points, "
            f"numbered lists, or headings.\n"
            f"2. Base your answer only on the context chunks provided.\n"
            f"3. Prefer information from the highest-relevance chunks.\n"
            f"4. {best_hint}"
            f"5. Only if the context contains absolutely no information "
            f"relevant to the question, respond with exactly: "
            f"\"I cannot answer this question based on the provided documents.\"\n"
            f"6. End your answer by citing the source file and page "
            f"(e.g. 'Source: filename.pdf, Page 5').\n"
            f"7. Do NOT use Markdown formatting or asterisks like **bold** or *italics*. Answer in plain text.\n\n"
            f"=== CONTEXT CHUNKS ===\n{context}\n\n"
            f"{history_section}"
            f"=== QUESTION ===\n{question}\n\n"
            f"=== ANSWER (one paragraph, no lists) ===\n"
        )

        prompt_tokens = self.tracker.count(prompt)
        full_answer = ""

        try:
            for chunk in self.llm.stream(prompt):
                text = chunk if isinstance(chunk, str) else str(chunk)
                full_answer += text
                yield json.dumps({"type": "token", "text": text}) + "\n"
        except Exception as e:
            yield json.dumps({"type": "error", "detail": str(e)}) + "\n"
            return

        full_answer = self._flatten_to_paragraph(full_answer.strip())
        comp_tokens = self.tracker.count(full_answer)

        yield json.dumps({
            "type":        "agent2_meta",
            "answer":      full_answer,
            "provenance":  [
                {"source": p.source, "page": p.page, "chunk_index": p.chunk_index,
                 "relevance": p.relevance, "preview": p.preview}
                for p in provenance
            ],
            "token_usage": {"prompt_tokens":     prompt_tokens,
                            "completion_tokens": comp_tokens,
                            "total_tokens":      prompt_tokens + comp_tokens},
            "elapsed_sec": round(time.time() - t0, 2),
            "chunks_used": len(selected),
        }) + "\n"

    # ── Post-processing ────────────────────────────────────────────────────────

    def _flatten_to_paragraph(self, text: str) -> str:
        """
        If the LLM still returned a bullet list despite instructions,
        collapse it into a single flowing paragraph.
        Detects lines starting with -, *, •, or numbers like '1.'
        """
        lines = text.split('\n')
        bullet_chars = ('-', '*', '•', '–')

        # Detect if response is list-heavy (more than 2 bullet lines)
        bullet_lines = [
            l.strip() for l in lines
            if l.strip() and (
                l.strip()[0] in bullet_chars
                or (len(l.strip()) > 2 and l.strip()[0].isdigit()
                    and l.strip()[1] in '.)')
            )
        ]

        if len(bullet_lines) <= 2:
            # Not a list — return as-is
            return text

        # Strip bullet markers and join into a paragraph
        clean = []
        for l in lines:
            stripped = l.strip()
            if not stripped:
                continue
            # Remove leading bullet/number markers
            for char in bullet_chars:
                if stripped.startswith(char):
                    stripped = stripped[1:].strip()
                    break
            # Remove leading "1. " / "2. " style
            if len(stripped) > 2 and stripped[0].isdigit() and stripped[1] in '.)':
                stripped = stripped[2:].strip()
            if stripped:
                clean.append(stripped)

        return ' '.join(clean)