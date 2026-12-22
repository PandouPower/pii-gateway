"""Reversible PII masking engine.

The engine replaces sensitive spans with typed placeholders such as ``[PHONE_1]``
and keeps a per-session mapping so responses can be restored before they reach
the caller. Mappings are never written to disk in plain text.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import jieba
import jieba.posseg as pseg

jieba.setLogLevel(logging.ERROR)

# Built-in regex detection rules. Order matters: the most specific patterns run first.
BUILTIN_RULES: dict[str, re.Pattern[str]] = {
    "email": re.compile(
        r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![A-Za-z0-9-])"
    ),
    "id_card_cn": re.compile(
        r"(?<![0-9A-Za-z])[1-9]\d{5}(?:19|20)\d{2}"
        r"(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![0-9A-Za-z])"
    ),
    "bank_card": re.compile(r"(?<!\d)(?:62|4\d|5[1-5])\d{14,17}(?!\d)"),
    "license_plate": re.compile(
        r"(?<![A-Za-z0-9])[京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼使领]"
        r"[A-HJ-NP-Z][A-HJ-NP-Z0-9]{4,5}[A-HJ-NP-Z0-9挂学警港澳](?![A-Za-z0-9])"
    ),
    "phone_cn": re.compile(r"(?<![0-9A-Za-z])1[3-9]\d{9}(?![0-9A-Za-z])"),
}

# jieba part-of-speech tags mapped to rule names. These run after the regex rules.
NER_RULES: dict[str, str] = {
    "person_name": "nr",
    "organization": "nt",
    "location": "ns",
}

# Words jieba's POS tagger labels as person / organization / location names but
# that are common vocabulary, not PII (found by running pii-bench).
NER_STOPWORDS = frozenset(
    {"银行卡", "支付宝", "谢谢", "长度", "城市", "满意度", "籍贯", "盖章", "财务部", "今天下午"}
)

RULE_ORDER = [
    "email",
    "id_card_cn",
    "bank_card",
    "license_plate",
    "phone_cn",
    "person_name",
    "organization",
    "location",
]

# Placeholder prefix for each rule type.
PLACEHOLDER_PREFIX = {
    "email": "EMAIL",
    "id_card_cn": "ID_CARD",
    "bank_card": "BANK_CARD",
    "license_plate": "PLATE",
    "phone_cn": "PHONE",
    "person_name": "PERSON",
    "organization": "ORG",
    "location": "LOCATION",
}

PLACEHOLDER_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)_(\d+)\]")

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"


def _luhn_valid(value: str) -> bool:
    """Validate a bank card number with the Luhn checksum."""
    total = 0
    for index, char in enumerate(reversed(value)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _id_card_valid(value: str) -> bool:
    """Validate the GB 11643-1999 check digit of an 18-digit Chinese ID number."""
    total = sum(int(char) * weight for char, weight in zip(value[:17], _ID_WEIGHTS))
    return _ID_CHECK_CODES[total % 11] == value[17].upper()


# Rules that reject regex matches failing a checksum.
VALIDATORS: dict[str, Callable[[str], bool]] = {
    "id_card_cn": _id_card_valid,
    "bank_card": _luhn_valid,
}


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
        self.rules, self.ner_rules = self._build_rules(rules, custom_patterns)
        self.whitelist = set(whitelist or [])
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        # session_id -> {placeholder: original}
        self._sessions: dict[str, dict[str, str]] = {}
        self._touched: dict[str, float] = {}
        if self.ner_rules:
            jieba.initialize()

    @staticmethod
    def _build_rules(
        rules: list[str] | None, custom_patterns: list[dict[str, str]] | None
    ) -> tuple[list[tuple[str, re.Pattern[str]]], list[str]]:
        regex_rules: list[tuple[str, re.Pattern[str]]] = []
        ner_rules: list[str] = []
        for name in RULE_ORDER:
            if rules is not None and name not in rules:
                continue
            if name in NER_RULES:
                ner_rules.append(name)
            else:
                regex_rules.append((name, BUILTIN_RULES[name]))
        for custom in custom_patterns or []:
            name = custom.get("name", "").strip()
            pattern = custom.get("pattern", "")
            if not name or not pattern:
                continue
            regex_rules.append((name, re.compile(pattern)))
        return regex_rules, ner_rules

    # ------------------------------------------------------------------ masking

    def mask(self, text: str, session_id: str = "default") -> MaskResult:
        """Replace PII spans with placeholders and remember the mapping."""
        with self._lock:
            mapping = self._session(session_id)
            entities: list[dict[str, str]] = []
            masked = text
            for name, pattern in self.rules:
                prefix = PLACEHOLDER_PREFIX.get(name, name.upper())
                validator = VALIDATORS.get(name)
                counter = self._counter(mapping, prefix)

                def _replace(match: re.Match[str]) -> str:
                    nonlocal counter
                    value = match.group(0)
                    if value in self.whitelist:
                        return value
                    if validator is not None and not validator(value):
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
            if self.ner_rules:
                masked = self._mask_ner(masked, mapping, entities)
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

    def _mask_ner(
        self,
        text: str,
        mapping: dict[str, str],
        entities: list[dict[str, str]],
    ) -> str:
        """Mask person / organization / location tokens flagged by jieba."""
        pieces: list[str] = []
        for word, flag in pseg.cut(text):
            rule = self._ner_rule(flag)
            if (
                rule is None
                or rule not in self.ner_rules
                or len(word) < 2
                or word in self.whitelist
                or word in NER_STOPWORDS
            ):
                pieces.append(word)
                continue
            placeholder = next(
                (key for key, original in mapping.items() if original == word), None
            )
            if placeholder is None:
                prefix = PLACEHOLDER_PREFIX[rule]
                placeholder = f"[{prefix}_{self._counter(mapping, prefix) + 1}]"
                mapping[placeholder] = word
                entities.append({"type": rule, "placeholder": placeholder})
            pieces.append(placeholder)
        return "".join(pieces)

    @staticmethod
    def _ner_rule(flag: str) -> str | None:
        for name, tag in NER_RULES.items():
            if flag.startswith(tag):
                return name
        return None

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
