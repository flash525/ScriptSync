"""Unicode-aware text normalization used for matching script text to transcripts."""

from __future__ import annotations

import re
import unicodedata

# Apostrophes are dropped (don't -> dont) so contractions match Whisper's spelling either way.
_APOSTROPHES = {"'", "’", "‘", "ʼ", "`", "´"}
_WS = re.compile(r"\s+")
# Bidi control characters often pasted along with Urdu / Arabic text.
_BIDI_CONTROLS = dict.fromkeys(map(ord, "‎‏‪‫‬‭‮⁦⁧⁨⁩"), None)
# Arabic tatweel (kashida) is decorative only.
_TATWEEL = "ـ"


def normalize_text(text: str) -> str:
    """Normalize text for fuzzy matching.

    Applies NFKC, case folding, removes punctuation/symbols (keeping combining marks so
    Devanagari, Urdu and Arabic words stay intact), strips bidi controls and collapses whitespace.

    Args:
        text: Raw text in any script.

    Returns:
        Normalized text; words separated by single spaces.
    """
    text = unicodedata.normalize("NFKC", text).translate(_BIDI_CONTROLS).replace(_TATWEEL, "")
    text = text.casefold()
    out: list[str] = []
    for ch in text:
        if ch in _APOSTROPHES:
            continue
        cat = unicodedata.category(ch)
        if cat[0] in ("L", "N", "M"):
            out.append(ch)
        elif cat[0] == "Z" or ch.isspace():
            out.append(" ")
        elif cat[0] in ("P", "S", "C"):
            out.append(" ")
        else:
            out.append(ch)
    return _WS.sub(" ", "".join(out)).strip()


def tokenize(text: str) -> list[str]:
    """Normalize text and split it into word tokens."""
    normalized = normalize_text(text)
    return normalized.split() if normalized else []
