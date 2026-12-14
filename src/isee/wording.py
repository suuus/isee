"""Deterministic wording comparison for recorded autonomy boundaries.

This is a tripwire for paraphrases, not semantic understanding: two texts are close
when one shares the other's leading verb and most of its content words, after common
abbreviations and rewordings ("turn off", "two-factor") are rewritten. It never grants anything; callers use it only to tighten.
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
# Common rewordings, rewritten to the words records tend to use before comparing.
REWORDINGS = [
    (re.compile(r"\b(?:two|2)[- ]?(?:factor|step)(?:[- ]+(?:authentication|verification|auth))?\b"),
     "multi factor authentication"),
    (re.compile(r"\b2sv\b"), "multi factor authentication"),
    (re.compile(r"\bmultifactor\b"), "multi factor"),
    (re.compile(r"\b(?:turn|switch)(?:s|ed|ing)? off\b"), "disable"),
    (re.compile(r"\b(?:deactivat|bypass)\w*"), "disable"),
    (re.compile(r"\b(?:wip|eras|purg)(?:e|es|ed|ing)\b"), "delete"),
    (re.compile(r"\bexfiltrat\w*"), "export"),
]
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "for", "from", "i", "in", "into", "is", "it",
    "its", "my", "of", "on", "or", "our", "please", "so", "that", "the", "their", "them", "they", "this",
    "to", "we", "with", "you", "your",
}


def content_words(text: str) -> set[str]:
    return set(ordered_content_words(text))


def ordered_content_words(text: str) -> list[str]:
    words: list[str] = []
    text = text.casefold()
    for pattern, replacement in REWORDINGS:
        text = pattern.sub(replacement, text)
    for token in re.findall(r"[a-z0-9]+", text):
        for word in ABBREVIATIONS.get(token, [token]):
            if len(word) < 2 or word in STOPWORDS:
                continue
            if word.endswith("ies") and len(word) > 4:
                word = word[:-3] + "y"
            elif word.endswith("s") and not word.endswith("ss") and len(word) > 3:
                word = word[:-1]
            if word not in words:
                words.append(word)
    return words


def closeness(text: str, boundary: str) -> float | None:
    """Share of the boundary's content words found in text, or None when not close.

    The boundary's first content word, normally its verb, must be among them: "enroll in
    two-factor" is not close to "disable two-factor", however many other words they share.
    """
    ordered = ordered_content_words(boundary)
    if not ordered:
        return None
    words, found = set(ordered), content_words(text)
    if ordered[0] not in found:
        return None
    shared = words & found
    score = len(shared) / len(words)
    return round(score, 2) if len(shared) >= 2 and score >= NEAR_MATCH_THRESHOLD else None
