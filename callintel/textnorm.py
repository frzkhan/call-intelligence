"""Spelling folding shared by search and moments: Arabic/Urdu letter variants, diacritics, case."""
from __future__ import annotations

import re

DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭ]")
# Arabic forms that Urdu keyboards in the region produce for the same letter.
FOLD = str.maketrans({"ي": "ی", "ى": "ی", "ئ": "ی", "ك": "ک", "ہ": "ه", "ۃ": "ه", "ؤ": "و"})


def normalize(value: str) -> str:
    return DIACRITICS.sub("", value.translate(FOLD)).casefold().strip()
