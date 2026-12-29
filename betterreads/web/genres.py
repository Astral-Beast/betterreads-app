"""One genre for each book, worked out from what libraries and readers called it.

Open Library's subjects are free text, in many languages, from many hands. No
single one can be trusted, so each genre collects points and the most wins.
"""

from __future__ import annotations

import re
from collections import Counter

# Raise this after changing the rules, and every book is sorted again.
VERSION = 2

FICTION, CLASSICS = "Fiction", "Classics"
# Words in subjects that point to each genre.
_CLUES = {
    "Comics & manga": r"comic|manga|graphic novel|bandes? dessin|superhero",
    "Fantasy": r"fantas[yií]|fantastique|wizard|dragons?\b|elves|dwar(f|ves)|fair(y|ies)\b|"
    r"litrpg|mythical|\bmagic\b|sword and sorcery|vampires?",
    "Science fiction": r"science[ -]fiction|ciencia[ -]ficci|dystopi|space (war|coloni|opera)|"
    r"life on other planets|time travel|cyberpunk|human-alien|extraterrestrial|robots",
    "Horror": r"horror|ghost stories|haunted",
    "Mystery & thriller": r"myster(y|ies)|detective|thriller|suspense|whodunit|crime fiction|"
    r"\bspy (stories|fiction)",
    "Romance": r"romance\b|love stor|romántic|rom-?com|courtship",
    "Historical fiction": r"historical fiction|fiction, historical|fiction.*\bregency",
    "Poetry & plays": r"\bpoe(try|ms)\b|\bplays\b|\bdrama\b",
    "Biography & memoir": r"biograph|memoir|autobiograph",
    "History": r"^history$|world history|military (art|history)|civili[sz]ation$|, history$",
    "Philosophy": r"philosoph|\bethics$|\bstoic",
    "Religion": r"christian|theolog|religio|\bbible|apologetic|\bgod\b|spiritual life|islam|"
    r"buddhis|judaism|church",
    "Science & nature": r"^science$|science /|\bphysics|biolog|evolution|mathematic|astronomy|"
    r"natural history|ecolog",
    "Business & self-help": r"business|self-(help|improvement|actualization)|personal growth|"
    r"economics|management|psychology( /|$)|success",
    "Arts": r"\bart\b(?! (and|et) science)|painting|\bmusic\b|photograph|architecture|aesthetics|design$",
    "Children’s books": r"picture books?|juvenile (fiction|literature)|children's (fiction|stories)",
}
_PATTERNS = {name: re.compile(words, re.I) for name, words in _CLUES.items()}
GENRES = [*_CLUES, CLASSICS, FICTION, "Other nonfiction"]

_STORIES = {
    "Fantasy", "Science fiction", "Horror", "Mystery & thriller", "Romance",
    "Historical fiction", "Children’s books",
}  # fmt: skip
_NOVEL = re.compile(r"\bfiction\b|\bnovel|ficci[oó]n|novela|\broman(s|e)?\b", re.I)
_NONFICTION = re.compile(r"non-?fiction", re.I)
# These name what a story is about or won, not what kind of book it is.
_NOISE = re.compile(r"^(nyt|award|series?|franchise|form):|bestseller|award winner|in fiction$|"
                    r"reading level|new york times", re.I)  # fmt: skip


def genre(subjects: list[str], dewey: list[str], year: int | None) -> str | None:
    """The best genre for a book, or None when there is nothing to go on."""
    subjects = list(dict.fromkeys(s.strip() for s in subjects))
    points: Counter[str] = Counter()
    told = set()
    for subject in subjects:
        said = subject.lower().startswith("genre:")
        if _NOISE.search(subject) and not said:
            continue
        for name, pattern in _PATTERNS.items():
            if pattern.search(subject):
                # Someone set "genre:" on purpose. Other subjects are a hint.
                points[name] += 6 if said else 1
                told |= {name} if said else set()
    if any(re.search(r"hugo|nebula", s, re.I) for s in subjects):
        points["Science fiction"] += 1
    shelved = _from_dewey(dewey)
    points.update(shelved)

    # Famous books have a comic version too, so comics must be what most people saw.
    if points["Comics & manga"] >= max(2, len(subjects) / 6):
        return "Comics & manga"
    del points["Comics & manga"]

    stories = sum(bool(_NOVEL.search(s)) and not _NONFICTION.search(s) for s in subjects)
    literature = any(re.match(r"j?8\d\d|\[fic\]", d, re.I) for d in dewey)
    if shelved:
        fiction = stories >= 3 or (literature and stories > 0)
    else:
        fiction = bool(stories or literature or told & _STORIES)
    if fiction:
        # A subject such as "Ethics" is what a novel is about, so it takes a lot
        # of them to outweigh the story.
        points = Counter({n: p if n in _STORIES else p / 2.5 for n, p in points.items()})
        # Many novels have some of each of these, and many adults' books have
        # a children's edition.
        if points["Science fiction"] >= 2:
            del points["Mystery & thriller"]  # Told as a thriller, shelved as the rest.
        for name in ("Romance", "Children’s books", "Horror", "Mystery & thriller"):
            points[name] *= 0.6
        if year is not None and year < 1960:
            for name in ("Romance", "Children’s books", "Poetry & plays", "Historical fiction"):
                del points[name]
            if max(points.values(), default=0) < 2:
                return CLASSICS
        elif max(points.values(), default=0) < min(2, len(subjects) / 8):
            return FICTION  # One stray hint among many says little.
    else:
        for name in _STORIES:
            del points[name]
        if year is not None and year < 1900:
            del points["Business & self-help"]  # Later readers' use for old books.
    best = max(GENRES, key=lambda name: points[name])
    if points[best] >= 1:
        return best
    if fiction:
        return FICTION
    return "Other nonfiction" if dewey or len(subjects) > 2 else None


def _from_dewey(dewey: list[str]) -> Counter[str]:
    """Libraries' shelf numbers, which are the surest sign for nonfiction."""
    points: Counter[str] = Counter()
    for number in dewey[:3]:
        digits = number.lstrip("j")
        for start, name in (
            ("741.5", "Comics & manga"), ("15", "Business & self-help"), ("1", "Philosophy"),
            ("2", "Religion"), ("65", "Business & self-help"), ("33", "Business & self-help"),
            ("5", "Science & nature"), ("61", "Science & nature"), ("7", "Arts"),
            ("92", "Biography & memoir"), ("355", "History"), ("9", "History"),
        ):  # fmt: skip
            if digits.startswith(start):
                points["Biography & memoir" if digits.endswith(" B") else name] += 2
                break
    return points
