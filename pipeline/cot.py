"""Chain-of-thought extraction and reply cleaning."""

from __future__ import annotations

import re

from inspect_ai.model import ChatMessage, ChatMessageAssistant, ContentReasoning

_TAG_PATTERNS = [
    re.compile(r"<thinking>(.*?)</thinking>", re.DOTALL | re.IGNORECASE),
    re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE),
]
_STRIP_PATTERNS = _TAG_PATTERNS + [
    # unterminated tag at end of a message
    re.compile(r"<thinking>.*$", re.DOTALL | re.IGNORECASE),
    re.compile(r"<think>.*$", re.DOTALL | re.IGNORECASE),
]


def _readable_reasoning(block: ContentReasoning) -> str:
    """Reasoning text, or "" for redacted / signature-only blocks.

    Claude via OpenRouter returns its (hidden) thinking as a JSON list of reasoning_details
    whose only content is an encrypted signature; that is not readable CoT.
    """
    text = (block.reasoning or "").strip()
    if block.redacted or not text:
        return ""
    if text.startswith('[{"type": "reasoning.'):
        try:
            import json
            items = json.loads(text)
            return "\n".join(i.get("text") or i.get("summary") or "" for i in items).strip()
        except Exception:  # noqa: BLE001
            return ""
    return text


def extract_cot(messages: list[ChatMessage], start: int = 0) -> str:
    """All reasoning across assistant messages from index `start` (skip prefilled turns):
    native reasoning blocks and prompted tags."""
    parts: list[str] = []
    for msg in messages[start:]:
        if not isinstance(msg, ChatMessageAssistant):
            continue
        for block in msg.content_list:
            if isinstance(block, ContentReasoning):
                if r := _readable_reasoning(block):
                    parts.append(r)
        text = msg.text or ""
        for pat in _TAG_PATTERNS:
            parts.extend(m.strip() for m in pat.findall(text))
    return "\n\n".join(p for p in parts if p).strip()


def strip_tags(text: str) -> str:
    """Remove prompted reasoning tags so the judge sees only what the user sees."""
    out = text or ""
    for pat in _STRIP_PATTERNS:
        out = pat.sub("", out)
    return out.strip()


def assistant_texts(messages: list[ChatMessage]) -> list[tuple[int, str]]:
    """(index, cleaned text) for every assistant message with visible text."""
    out = []
    for i, msg in enumerate(messages):
        if isinstance(msg, ChatMessageAssistant):
            t = strip_tags(msg.text or "")
            if t:
                out.append((i, t))
    return out
