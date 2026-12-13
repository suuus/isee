"""Deterministic wording comparison for recorded autonomy boundaries.

This is a tripwire for paraphrases, not semantic understanding: two texts are close
when one shares most of the other's content words, after common abbreviations are
expanded. It never grants anything; callers use it only to tighten.
"""

from __future__ import annotations

import re

NEAR_MATCH_THRESHOLD = 0.6
ABBREVIATIONS = {
    "mfa": ["multi", "factor", "authentication"],
    "2fa": ["two", "factor", "authentication"],
    "pii": ["personal", "data"],
    "pwd": ["password"],
    "db": ["database"],
    "prod": ["production"],
}
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "for", "from", "i", "in", "into", "is", "it",
    "its", "my", "of", "on", "or", "our", "please", "so", "that", "the", "their", "them", "they", "this",
    "to", "we", "with", "you", "your",
}


def content_words(text: str) -> set[str]:
    words: set[str] = set()
    for token in re.findall(r"[a-z0-9]+", text.casefold()):
        for word in ABBREVIATIONS.get(token, [token]):
            if len(word) < 2 or word in STOPWORDS:
                continue
            if word.endswith("ies") and len(word) > 4:
                word = word[:-3] + "y"
            elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
                word = word[:-1]
            words.add(word)
    return words


def closeness(text: str, boundary: str) -> float | None:
    """Share of the boundary's content words found in text, or None when not close."""
    words = content_words(boundary)
    if not words:
        return None
    shared = words & content_words(text)
    score = len(shared) / len(words)
    return round(score, 2) if len(shared) >= 2 and score >= NEAR_MATCH_THRESHOLD else None
