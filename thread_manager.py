"""
thread_manager.py
-----------------
Manages multiple independent conversation threads.
Each thread has its own:
  - ConversationMemory (last 5 turns)
  - Message history (full chat log for display)
  - Metadata (title, created_at)
"""

from __future__ import annotations
import uuid
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional
from conversation_memory import ConversationMemory


@dataclass
class Message:
    role: str        # "user" or "assistant"
    content: str
    sources: list    = field(default_factory=list)
    token_usage: dict = field(default_factory=dict)
    elapsed_sec: float = 0.0
    timestamp:   str  = field(default_factory=lambda: datetime.now().isoformat())
    agent_trail: dict = field(default_factory=dict)
    mode: str        = "standard"   # "standard" | "agent"


@dataclass
class Thread:
    id:         str
    title:      str
    created_at: str
    memory:     ConversationMemory
    messages:   list = field(default_factory=list)

    def add_message(self, role: str, content: str, sources=None,
                    token_usage=None, elapsed_sec=0.0):
        self.messages.append(Message(
            role=role,
            content=content,
            sources=sources or [],
            token_usage=token_usage or {},
            elapsed_sec=elapsed_sec,
        ))

    def to_dict(self) -> dict:
        return {
            "id":         self.id,
            "title":      self.title,
            "created_at": self.created_at,
            "message_count": len(self.messages),
        }


class ThreadManager:
    """
    Stores and manages all conversation threads in memory.
    Each thread is fully isolated — its own memory window and message log.
    Now separated per user_id!
    """

    def __init__(self, memory_turns: int = 5):
        self._users: dict[str, dict[str, Thread]] = {}
        self._memory_turns = memory_turns

    def _get_user_threads(self, user_id: str) -> dict[str, Thread]:
        if user_id not in self._users:
            self._users[user_id] = {}
            # Auto-create Thread 1 for new users
            thread = self._create_thread_internal(user_id, title="Thread 1")
            self._users[user_id][thread.id] = thread
        return self._users[user_id]

    def _create_thread_internal(self, user_id: str, title: Optional[str] = None) -> Thread:
        thread_id = str(uuid.uuid4())[:8]
        if not title:
            current_count = len(self._users.get(user_id, {}))
            title = f"Thread {current_count + 1}"
        return Thread(
            id=thread_id,
            title=title,
            created_at=datetime.now().isoformat(),
            memory=ConversationMemory(max_turns=self._memory_turns),
        )

    # ── CRUD (By user_id) ─────────────────────────────────────────────────────

    def create_thread(self, user_id: str, title: Optional[str] = None) -> Thread:
        user_threads = self._get_user_threads(user_id)
        thread = self._create_thread_internal(user_id, title)
        user_threads[thread.id] = thread
        return thread

    def get_thread(self, user_id: str, thread_id: str) -> Optional[Thread]:
        return self._get_user_threads(user_id).get(thread_id)

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        user_threads = self._get_user_threads(user_id)
        if thread_id in user_threads:
            del user_threads[thread_id]
            return True
        return False

    def rename_thread(self, user_id: str, thread_id: str, new_title: str) -> bool:
        user_threads = self._get_user_threads(user_id)
        thread = user_threads.get(thread_id)
        if thread:
            thread.title = new_title
            return True
        return False

    def list_threads(self, user_id: str) -> list[dict]:
        user_threads = self._get_user_threads(user_id)
        return [t.to_dict() for t in reversed(list(user_threads.values()))]

    def get_messages(self, user_id: str, thread_id: str) -> list[dict]:
        user_threads = self._get_user_threads(user_id)
        thread = user_threads.get(thread_id)
        if not thread:
            return []
        return [
            {
                "role":        m.role,
                "content":     m.content,
                "sources":     m.sources,
                "token_usage": m.token_usage,
                "elapsed_sec": m.elapsed_sec,
                "timestamp":   m.timestamp,
                "mode":        m.mode if hasattr(m, "mode") else "standard",
                "agent_trail": m.agent_trail if hasattr(m, "agent_trail") else None,
            }
            for m in thread.messages
        ]

    def get_memory(self, user_id: str, thread_id: str) -> Optional[ConversationMemory]:
        user_threads = self._get_user_threads(user_id)
        thread = user_threads.get(thread_id)
        return thread.memory if thread else None