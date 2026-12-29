"""Text helpers shared by the index builder and the search code.

Both sides must normalise text in exactly the same way, or words that look
equal to a person will not match.
"""

from __future__ import annotations

import re
import unicodedata

# Words too common to help find a book. They still count, a little, in ranking.
STOPWORDS = frozenset(
    "a an and at by de der die el for from i in is it la le les of on or the to und with y".split()
)

_APOSTROPHES = re.compile("['\u2018\u2019\u02bc`]")
_WORD = re.compile(r"\w+")


def tokens(text: str) -> list[str]:
    """Split text into lower-case words without accents or apostrophes."""
    if not text.isascii():
        decomposed = unicodedata.normalize("NFKD", text)
        text = "".join(c for c in decomposed if not unicodedata.combining(c))
    return _WORD.findall(_APOSTROPHES.sub("", text).lower().replace("_", " "))


def is_latin(text: str) -> bool:
    """True if every letter in the text belongs to the Latin alphabet."""
    return all(ord(c) < 0x250 or 0x1E00 <= ord(c) < 0x1F00 for c in text if c.isalpha())


def deletes(word: str) -> set[str]:
    """The word itself plus every form with one character removed.

    Two words that share a form are close in spelling: this catches any single
    edit and many double ones, without comparing against every known word.
    """
    return {word} | {word[:i] + word[i + 1 :] for i in range(len(word))}


def edit_distance(a: str, b: str, limit: int) -> int:
    """Edits needed to turn a into b, where swapping neighbours counts as one.

    Returns limit + 1 as soon as the distance is known to exceed the limit.
    """
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    before_last: list[int] = []
    last = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        row = [i]
        for j, cb in enumerate(b, 1):
            cost = min(last[j] + 1, row[j - 1] + 1, last[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cost = min(cost, before_last[j - 2] + 1)
            row.append(cost)
        if min(row) > limit and min(last) > limit:
            return limit + 1
        before_last, last = last, row
    return min(last[-1], limit + 1)


def allowed_edits(word: str) -> int:
    """How many typos to forgive in a word of this length."""
    if len(word) < 3:
        return 0
    return 1 if len(word) == 3 else 2
