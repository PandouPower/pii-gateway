"""Helpers for the OpenAI-compatible proxy."""

from __future__ import annotations

import re
from collections.abc import Callable

# A trailing fragment that could still grow into a ``[TYPE_n]`` placeholder.
_PARTIAL_PLACEHOLDER = re.compile(r"\[[A-Z0-9_]*")


class StreamRestorer:
    """Restore placeholders in a streamed response.

    Placeholders may be split across SSE chunks (``[PHO`` + ``NE_1]``), so any
    trailing fragment that could become a placeholder is held back until the
    next chunk arrives or the stream is flushed.
    """

    def __init__(self, restore: Callable[[str], str]) -> None:
        self._restore = restore
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        self._buffer += chunk
        start = self._buffer.rfind("[")
        if start != -1 and "]" not in self._buffer[start:]:
            tail = self._buffer[start:]
            if _PARTIAL_PLACEHOLDER.fullmatch(tail):
                emit, self._buffer = self._buffer[:start], tail
                return self._restore(emit)
        emit, self._buffer = self._buffer, ""
        return self._restore(emit)

    def flush(self) -> str:
        emit, self._buffer = self._buffer, ""
        return self._restore(emit)
