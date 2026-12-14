"""Word-level diff between the original text and the corrected text (for the PDF, the UI and evaluation)."""
from __future__ import annotations

import difflib
import re


def words(text: str) -> list[str]:
    return text.split()


def _key(w: str) -> str:
    """Compare without punctuation and case, so 'Sir,' and 'sir' count as the same word."""
    return re.sub(r"[^\w]", "", w.lower())


def word_diff(original: str, corrected: str) -> list[tuple[str, list[str], list[str]]]:
    """List of operations: ('same', words, words) | ('replace', old, new) | ('delete', old, []) | ('insert', [], new)."""
    a, b = words(original), words(corrected)
    sm = difflib.SequenceMatcher(None, [_key(w) for w in a], [_key(w) for w in b], autojunk=False)
    ops = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            # punctuation/capitalization may differ; show the corrected version
            ops.append(("same", b[j1:j2], b[j1:j2]))
        elif tag == "replace":
            ops.append(("replace", a[i1:i2], b[j1:j2]))
        elif tag == "delete":
            ops.append(("delete", a[i1:i2], []))
        else:
            ops.append(("insert", [], b[j1:j2]))
    return ops


def changed_words(original: str, corrected: str) -> int:
    """Number of original words that were replaced or deleted (a measure of how much the LLM changed)."""
    return sum(len(o) for tag, o, _ in word_diff(original, corrected) if tag in ("replace", "delete")) + \
        sum(len(n) for tag, _, n in word_diff(original, corrected) if tag == "insert")
