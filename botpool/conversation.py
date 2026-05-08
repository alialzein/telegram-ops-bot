"""
Tiny in-memory conversation-state store.

Useful for templated commands like ``/sid`` where the bot needs to remember
"this chat is in stage X waiting for the form reply" between messages.

Keep this in memory only — it's per-laptop, per-process. If a laptop fails
over and another picks up the bot mid-conversation, the user just sees the
template again. That's deliberately simple.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ConversationState:
    """Free-form per-chat state. Use the ``data`` dict for anything you want."""

    chat_id:    int
    kind:       str = ""             # e.g. "sid_template", "cdr_confirm"
    stage:      str = ""             # e.g. "await_template", "await_confirm"
    data:       dict[str, Any] = field(default_factory=dict)
    expires_at: float = 0.0          # epoch seconds; 0 = never


class ConversationStore:
    """Thread-safe ``chat_id → ConversationState`` map with TTL.

    Methods are synchronous and cheap — safe to call from inside async
    handlers without ``await``.
    """

    def __init__(self):
        self._states: dict[int, ConversationState] = {}
        self._lock   = threading.Lock()

    def set(self, chat_id: int, *,
            kind: str, stage: str = "",
            data: dict[str, Any] | None = None,
            ttl_seconds: float = 300.0) -> ConversationState:
        st = ConversationState(
            chat_id=chat_id, kind=kind, stage=stage,
            data=dict(data or {}),
            expires_at=time.time() + ttl_seconds if ttl_seconds else 0.0,
        )
        with self._lock:
            self._states[chat_id] = st
        return st

    def get(self, chat_id: int) -> ConversationState | None:
        with self._lock:
            st = self._states.get(chat_id)
            if not st:
                return None
            if st.expires_at and time.time() > st.expires_at:
                self._states.pop(chat_id, None)
                return None
            return st

    def update(self, chat_id: int, **fields) -> ConversationState | None:
        with self._lock:
            st = self._states.get(chat_id)
            if not st:
                return None
            for k, v in fields.items():
                if k == "data" and isinstance(v, dict):
                    st.data.update(v)
                elif hasattr(st, k):
                    setattr(st, k, v)
            return st

    def clear(self, chat_id: int) -> None:
        with self._lock:
            self._states.pop(chat_id, None)
