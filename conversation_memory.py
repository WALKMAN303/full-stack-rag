"""
conversation_memory.py
----------------------
Stores the last N question/answer pairs in memory and injects
them into the RAG prompt so the model can reference prior turns.
"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass


@dataclass
class Turn:
    question: str
    answer:   str


class ConversationMemory:
    """
    Rolling window of the last `max_turns` conversation turns.
    Each turn holds one question and its answer.
    """

    def __init__(self, max_turns: int = 5):
        self.max_turns = max_turns
        self._history: deque[Turn] = deque(maxlen=max_turns)

    def add(self, question: str, answer: str):
        """Append a completed turn to memory."""
        self._history.append(Turn(question=question, answer=answer))

    def build_history_block(self) -> str:
        """
        Return a formatted string of past turns to inject into the prompt.
        Returns an empty string if there is no history yet.
        """
        if not self._history:
            return ""

        lines = ["=== CONVERSATION HISTORY (last turns) ==="]
        for i, turn in enumerate(self._history, 1):
            lines.append(f"[Turn {i}]")
            lines.append(f"User: {turn.question}")
            lines.append(f"Assistant: {turn.answer}")
        lines.append("=== END OF HISTORY ===")
        return "\n".join(lines)

    def clear(self):
        """Wipe all stored history."""
        self._history.clear()

    @property
    def turn_count(self) -> int:
        return len(self._history)

    def print_history(self):
        """Print the current memory window to the terminal."""
        if not self._history:
            print("No conversation history yet.")
            return
        print("\n" + "=" * 55)
        print(f"  CONVERSATION MEMORY  (last {self.max_turns} turns)")
        print("-" * 55)
        for i, turn in enumerate(self._history, 1):
            print(f"  [{i}] Q: {turn.question}")
            print(f"       A: {turn.answer[:120]}{'...' if len(turn.answer) > 120 else ''}")
        print("=" * 55 + "\n")
