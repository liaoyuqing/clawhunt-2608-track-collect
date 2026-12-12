"""Replace phone, identity-card and e-mail shaped values with fixed marks.

The replacement happens before persistence, so the database only ever stores
the mark.  Matching is applied to string values; numbers are converted with
str() first so a phone number sent as an integer is caught as well.  Non string
values keep their JSON type when nothing matches.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")

RULES = (
    ("phone", PHONE_RE, "{{PHONE}}"),
    ("id_card", ID_CARD_RE, "{{ID}}"),
    ("email", EMAIL_RE, "{{EMAIL}}"),
)

MARKS = {"phone": "{{PHONE}}", "id_card": "{{ID}}", "email": "{{EMAIL}}"}


@dataclass
class RedactStats:
    phone: int = 0
    id_card: int = 0
    email: int = 0

    @property
    def total(self) -> int:
        return self.phone + self.id_card + self.email

    def as_dict(self) -> dict[str, int]:
        return {"total": self.total, "phone": self.phone, "id_card": self.id_card, "email": self.email}


def _redact_text(text: str, stats: RedactStats) -> str:
    for kind, pattern, mark in RULES:
        text, hits = pattern.subn(mark, text)
        if hits:
            setattr(stats, kind, getattr(stats, kind) + hits)
    return text


def will_be_redacted(value: Any) -> bool:
    """True when a numeric value is going to be rewritten to a string mark.

    Used by schema validation: sending a phone number as an integer is not a
    type error because redaction turns it into the string mark before storage.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    text = str(value)
    return any(pattern.fullmatch(text) for _kind, pattern, _mark in RULES)


def redact_value(value: Any, stats: RedactStats, substring: bool = True) -> Any:
    if isinstance(value, str):
        return _redact_text(value, stats)
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        text = str(value)
        redacted = _redact_text(text, stats)
        if redacted != text:
            return redacted
        return value
    if isinstance(value, dict):
        return {key: redact_value(item, stats, substring) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_value(item, stats, substring) for item in value]
    return value


def redact_props(props: dict[str, Any], stats: RedactStats, substring: bool = True) -> dict[str, Any]:
    return {key: redact_value(value, stats, substring) for key, value in props.items()}
