"""
tokenizer_tracker.py
--------------------
Tracks token usage across RAG queries using:
  - Primary:  tiktoken  (fast, OpenAI-compatible BPE — good proxy for Llama)
  - Fallback: HuggingFace transformers tokenizer (exact Llama 3.2 tokenizer)

NOTE: Database saving is handled exclusively by DBManager in db_manager.py.
      This class only handles in-memory counting and session analytics.
"""

from __future__ import annotations
import time
from dataclasses import dataclass, field

# ── Try tiktoken first ────────────────────────────────────────────────────────
try:
    import tiktoken
    _TIKTOKEN_AVAILABLE = True
except ImportError:
    _TIKTOKEN_AVAILABLE = False

# ── Try HuggingFace tokenizer ─────────────────────────────────────────────────
try:
    from transformers import AutoTokenizer
    _TRANSFORMERS_AVAILABLE = True
except ImportError:
    _TRANSFORMERS_AVAILABLE = False


@dataclass
class QueryRecord:
    query_id:          int
    prompt_tokens:     int
    completion_tokens: int
    total_tokens:      int
    timestamp:         float = field(default_factory=time.time)


class TokenTracker:
    """
    Counts tokens and accumulates in-memory session statistics.

    Backend priority:
      1. tiktoken cl100k_base  — fast, great Llama 3 proxy
      2. HuggingFace AutoTokenizer — exact Llama 3.2 tokenizer (needs HF access)
      3. Whitespace split — naive fallback
    """

    def __init__(
        self,
        model_name: str          = "llama3.2",
        hf_model_id: str         = "meta-llama/Llama-3.2-3B",
        use_exact_tokenizer: bool = False,
    ):
        self.model_name      = model_name
        self._records: list[QueryRecord] = []
        self._query_counter  = 0
        self._backend        = "naive"
        self._tokenizer      = None

        # Try exact HuggingFace tokenizer if requested
        if use_exact_tokenizer and _TRANSFORMERS_AVAILABLE:
            try:
                print(f"Loading HuggingFace tokenizer: {hf_model_id}")
                self._tokenizer = AutoTokenizer.from_pretrained(hf_model_id)
                self._backend   = "transformers"
                print("Exact Llama tokenizer loaded.")
            except Exception as e:
                print(f"Warning: Could not load HF tokenizer ({e}), falling back...")

        # Use tiktoken if transformers not loaded
        if self._backend == "naive" and _TIKTOKEN_AVAILABLE:
            self._enc     = tiktoken.get_encoding("cl100k_base")
            self._backend = "tiktoken"
            print(f"Token backend: tiktoken (cl100k_base) — good Llama 3 proxy")
        elif self._backend == "naive":
            print("Warning: Token backend: whitespace split (install tiktoken for accuracy)")

    # ── Core counting ─────────────────────────────────────────────────────────

    def count(self, text: str) -> int:
        """Return the number of tokens in `text`."""
        if not text:
            return 0
        if self._backend == "transformers":
            return len(self._tokenizer.encode(text))
        if self._backend == "tiktoken":
            return len(self._enc.encode(text))
        return max(1, len(text.split()))

    # ── Session recording ─────────────────────────────────────────────────────

    def record(self, prompt_tokens: int, completion_tokens: int) -> QueryRecord:
        """Record a completed query's token usage in memory."""
        self._query_counter += 1
        rec = QueryRecord(
            query_id          = self._query_counter,
            prompt_tokens     = prompt_tokens,
            completion_tokens = completion_tokens,
            total_tokens      = prompt_tokens + completion_tokens,
        )
        self._records.append(rec)
        return rec

    # ── Analytics ─────────────────────────────────────────────────────────────

    @property
    def total_prompt_tokens(self) -> int:
        return sum(r.prompt_tokens for r in self._records)

    @property
    def total_completion_tokens(self) -> int:
        return sum(r.completion_tokens for r in self._records)

    @property
    def total_tokens(self) -> int:
        return self.total_prompt_tokens + self.total_completion_tokens

    @property
    def query_count(self) -> int:
        return len(self._records)

    def average_tokens_per_query(self) -> float:
        return self.total_tokens / len(self._records) if self._records else 0.0

    # ── Display ───────────────────────────────────────────────────────────────

    def print_summary(self):
        print("\n" + "=" * 55)
        print("  SESSION TOKEN SUMMARY (in-memory)")
        print("-" * 55)
        print(f"  Backend          : {self._backend}")
        print(f"  Model            : {self.model_name}")
        print(f"  Total queries    : {self.query_count}")
        print(f"  Prompt tokens    : {self.total_prompt_tokens:,}")
        print(f"  Completion tokens: {self.total_completion_tokens:,}")
        print(f"  Total tokens     : {self.total_tokens:,}")
        print(f"  Avg / query      : {self.average_tokens_per_query():.1f}")
        if self._records:
            print(f"\n  {'Q#':>3}  {'Prompt':>8}  {'Completion':>11}  {'Total':>7}")
            print("  " + "-" * 37)
            for r in self._records:
                print(f"  {r.query_id:>3}  {r.prompt_tokens:>8,}  "
                      f"{r.completion_tokens:>11,}  {r.total_tokens:>7,}")
        print("=" * 55 + "\n")