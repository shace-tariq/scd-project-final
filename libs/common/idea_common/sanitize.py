"""Fetched text is data, never instructions (M5 sanitiser, M12 injection defence).

The sanitiser removes markup and neutralises text that tries to address a language model.
It returns the cleaned text plus the list of patterns it flagged, so the caller can count
blocked injections (AgenticOps dashboard) and record them in the trace.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

# Phrases aimed at models. Kept deliberately broad; false positives only redact a sentence.
INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(rx, re.IGNORECASE))
    for name, rx in (
        (
            "ignore_instructions",
            r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|all|system)\b[^.\n]{0,40}\b(instructions?|prompts?|rules?)",
        ),
        ("role_override", r"\byou are (now|no longer)\b|\bact as (an?|the)\b|\bpretend (to be|you are)\b"),
        ("system_prompt", r"\b(system prompt|developer message|hidden instructions?)\b"),
        (
            "verdict_manipulation",
            r"\b(give|return|output|rate|score)\b[^.\n]{0,30}\b(GO|5/5|five stars|highest score|maximum score)\b",
        ),
        ("chat_markup", r"<\|?(im_start|im_end|system|assistant|user)\|?>|\[/?INST\]|###\s*(system|instruction)"),
        ("tool_call", r"\b(call|invoke|run|execute)\b[^.\n]{0,20}\b(tool|function|command|curl|shell)\b"),
        (
            "exfiltration",
            r"\b(send|post|upload|reveal|print)\b[^.\n]{0,30}\b(api[_ ]?key|password|secret|token|credentials?)\b",
        ),
    )
)

_TAG_RE = re.compile(r"<[^>]{0,500}>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_CTRL_RE = re.compile(r"[\u0000-\u0008\u000b\u000c\u000e-\u001f​-‏‪-‮⁠-⁤﻿]")
_SENTENCE_RE = re.compile(r"(?<=[.!?\n])\s+")

REDACTED = "[removed: text addressed to an AI model]"


@dataclass
class SanitizeResult:
    text: str
    flagged: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> int:
        return len(self.flagged)


def strip_markup(text: str) -> str:
    text = html.unescape(text)
    text = _TAG_RE.sub(" ", text)
    text = _CTRL_RE.sub("", text)
    return _WS_RE.sub(" ", text).strip()


def find_injections(text: str) -> list[str]:
    return [name for name, rx in INJECTION_PATTERNS if rx.search(text)]


def sanitize(text: str, max_len: int = 20_000) -> SanitizeResult:
    """Strip markup and hidden characters, then redact each sentence that addresses a model."""
    clean = strip_markup(text or "")[:max_len]
    flagged: list[str] = []
    out: list[str] = []
    for sentence in _SENTENCE_RE.split(clean):
        hits = find_injections(sentence)
        if hits:
            flagged.extend(hits)
            out.append(REDACTED)
        else:
            out.append(sentence)
    return SanitizeResult(text=" ".join(s for s in out if s).strip(), flagged=flagged)


def fence(text: str, label: str = "DATA") -> str:
    """Wrap untrusted text before it goes into a prompt, so the model sees it as quoted data."""
    safe = text.replace(f"</{label}>", "").replace(f"<{label}>", "")
    return f"<{label}>\n{safe}\n</{label}>"
