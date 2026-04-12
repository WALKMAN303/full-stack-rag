"""
conversation_memory.py
----------------------
Manages a rolling window of conversation turns for RAG context.
"""

from dataclasses import dataclass

@dataclass
class ConversationTurn:
    question: str
    answer:   str

class ConversationMemory:
    """
    Holds the last N turns of the conversation to provide short-term 
    context to the LLM.
    """
    def __init__(self, max_turns: int = 5):
        self.max_turns = max_turns
        self._history: list[ConversationTurn] = []

    def add(self, question: str, answer: str):
        """Append a new turn and prune if exceeding max_turns."""
        self._history.append(ConversationTurn(question=question, answer=answer))
        if len(self._history) > self.max_turns:
            self._history.pop(0)

    def build_history_block(self) -> str:
        """
        Format the history into a string block for the LLM prompt.
        """
        if not self._history:
            return ""
        
        lines = ["=== CONVERSATION HISTORY ==="]
        for i, turn in enumerate(self._history, 1):
            lines.append(f"User: {turn.question}")
            lines.append(f"Assistant: {turn.answer}")
        return "\n".join(lines)

    def clear(self):
        """Reset the conversation history."""
        self._history = []

    def print_history(self):
        """CLI helper to display the current memory."""
        if not self._history:
            print("History is empty.")
            return
        
        print("\n--- Current Memory ---")
        for i, turn in enumerate(self._history, 1):
            print(f"{i}. Q: {turn.question}")
            print(f"   A: {turn.answer}")
        print("----------------------")