"""Reversible PII masking engine.

The engine replaces sensitive spans with typed placeholders such as ``[PHONE_1]``
and keeps a per-session mapping so responses can be restored before they reach
the caller. Mappings are never written to disk in plain text.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field

# Built-in detection rules. Order matters: the most specific patterns run first.
BUILTIN_RULES: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "id_card_cn": re.compile(
        r"(?<![0-9A-Za-z])[1-9]\d{5}(?:19|20)\d{2}"
        r"(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![0-9A-Za-z])"
    ),
    "bank_card": re.compile(r"(?<!\d)(?:62|4\d|5[1-5])\d{14,17}(?!\d)"),
    "phone_cn": re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
}

RULE_ORDER = ["email", "id_card_cn", "bank_card", "phone_cn"]

# Placeholder prefix for each rule type.
PLACEHOLDER_PREFIX = {
    "email": "EMAIL",
    "id_card_cn": "ID_CARD",
    "bank_card": "BANK_CARD",
    "phone_cn": "PHONE",
}

PLACEHOLDER_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)_(\d+)\]")


@dataclass
class MaskResult:
    """Result of masking a piece of text."""

    text: str
    entities: list[dict[str, str]] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.entities)


class Masker:
    """Thread-safe, in-memory reversible masker with per-session TTL."""

    def __init__(
        self,
        rules: list[str] | None = None,
        whitelist: list[str] | None = None,
        custom_patterns: list[dict[str, str]] | None = None,
        ttl_seconds: int = 1800,
    ) -> None:
        self.rules = self._build_rules(rules, custom_patterns)
        self.whitelist = set(whitelist or [])
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        # session_id -> {placeholder: original}
        self._sessions: dict[str, dict[str, str]] = {}
        self._touched: dict[str, float] = {}

    @staticmethod
    def _build_rules(
        rules: list[str] | None, custom_patterns: list[dict[str, str]] | None
    ) -> list[tuple[str, re.Pattern[str]]]:
        selected: list[tuple[str, re.Pattern[str]]] = []
        for name in RULE_ORDER:
            if rules is None or name in rules:
                selected.append((name, BUILTIN_RULES[name]))
        for custom in custom_patterns or []:
            name = custom.get("name", "").strip()
            pattern = custom.get("pattern", "")
            if not name or not pattern:
                continue
            selected.append((name, re.compile(pattern)))
        return selected

    # ------------------------------------------------------------------ masking

    def mask(self, text: str, session_id: str = "default") -> MaskResult:
        """Replace PII spans with placeholders and remember the mapping."""
        with self._lock:
            mapping = self._session(session_id)
            entities: list[dict[str, str]] = []
            masked = text
            for name, pattern in self.rules:
                prefix = PLACEHOLDER_PREFIX.get(name, name.upper())
                counter = self._counter(mapping, prefix)

                def _replace(match: re.Match[str]) -> str:
                    nonlocal counter
                    value = match.group(0)
                    if value in self.whitelist:
                        return value
                    for placeholder, original in mapping.items():
                        if original == value:
                            return placeholder
                    counter += 1
                    placeholder = f"[{prefix}_{counter}]"
                    mapping[placeholder] = value
                    entities.append({"type": name, "placeholder": placeholder})
                    return placeholder

                masked = pattern.sub(_replace, masked)
            return MaskResult(text=masked, entities=entities)

    def restore(self, text: str, session_id: str = "default") -> str:
        """Put original values back for every known placeholder in the text."""
        with self._lock:
            mapping = self._session(session_id)
            if not mapping:
                return text

            def _replace(match: re.Match[str]) -> str:
                placeholder = match.group(0)
                return mapping.get(placeholder, placeholder)

            return PLACEHOLDER_RE.sub(_replace, text)

    # ------------------------------------------------------------------ helpers

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)
            self._touched.pop(session_id, None)

    def _session(self, session_id: str) -> dict[str, str]:
        now = time.time()
        self._evict_expired(now)
        if session_id not in self._sessions:
            self._sessions[session_id] = {}
        self._touched[session_id] = now
        return self._sessions[session_id]

    def _evict_expired(self, now: float) -> None:
        expired = [
            sid
            for sid, ts in self._touched.items()
            if now - ts > self.ttl_seconds
        ]
        for sid in expired:
            self._sessions.pop(sid, None)
            self._touched.pop(sid, None)

    @staticmethod
    def _counter(mapping: dict[str, str], prefix: str) -> int:
        highest = 0
        for placeholder in mapping:
            if placeholder.startswith(f"[{prefix}_"):
                try:
                    highest = max(highest, int(placeholder[len(prefix) + 2 : -1]))
                except ValueError:
                    continue
        return highest
