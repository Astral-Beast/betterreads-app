"""Tests for the search index, using a tiny made-up set of downloads."""

import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from betterreads.build_index import CheckFailed, author_name, book_count, build, choose_titles
from betterreads.search import BookIndex
from betterreads.text import edit_distance, tokens


def write(folder: Path, name: str, records: list[dict]) -> None:
    with gzip.open(folder / f"{name}.gz", "wt", encoding="utf-8") as f:
        for rec in records:
            f.write(f"{rec['type']['key']}\t{rec['key']}\t1\t2026-01-01\t{json.dumps(rec)}\n")


def work(number, title, author, **extra):
    return {
        "type": {"key": "/type/work"},
        "key": f"/works/OL{number}W",
        "title": title,
        "authors": [{"author": {"key": f"/authors/OL{author}A"}}],
        **extra,
    }


def edition(number, of, title, language="eng", **extra):
    return {
        "type": {"key": "/type/edition"},
        "key": f"/books/OL{number}M",
        "works": [{"key": f"/works/OL{of}W"}],
        "title": title,
        "languages": [{"key": f"/languages/{language}"}],
        **extra,
    }


def author(number, name, **extra):
    return {
        "type": {"key": "/type/author"},
        "key": f"/authors/OL{number}A",
        "name": name,
        **extra,
    }


class SearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        folder = Path(cls.tmp.name)
        write(
            folder,
            "works",
            [
                work(1, "Piranesi", 1, covers=[-1, 11]),
                work(2, "Project Hail Mary", 2),
                work(3, "ノルウェイの森", 3),
                work(4, "The Handmaid's Tale", 4),
                work(5, "The Hobbit", 5),
                work(6, "Nobody Has Shelved This", 5),
                work(7, "The Making of The Hobbit", 1),
            ],
        )
        write(
            folder,
            "editions",
            [
                edition(1, 2, "Project Hail Mary", covers=[22], publish_date="May 4, 2021"),
                edition(2, 3, "Norwegian Wood", publish_date="2000"),
                edition(3, 3, "Naokos Lächeln", "ger", publish_date="1989"),
                edition(4, 6, "Nobody Has Shelved This"),
            ],
        )
        write(
            folder,
            "authors",
            [
                author(1, "Susanna Clarke"),
                author(2, "Andy Weir"),
                author(3, "村上春樹", alternate_names=["Murakami, Haruki", "Haruki Murakami"]),
                author(4, "Margaret Atwood"),
                author(5, "J.R.R. Tolkien"),
            ],
        )
        write(
            folder,
            "redirects",
            [
                {
                    "type": {"key": "/type/redirect"},
                    "key": "/works/broken",
                    "location": "/works/OL5W",
                },
                {
                    "type": {"key": "/type/redirect"},
                    "key": "/works/OL99W",
                    "location": "/works/OL5W",
                },
            ],
        )
        with gzip.open(folder / "reading-log.gz", "wt") as f:
            for number, count in [(1, 40), (2, 50), (3, 30), (4, 20), (99, 60), (7, 6)]:
                f.write(f"/works/OL{number}W\t\\N\tAlready Read\t2026-01-01\n" * count)
        with gzip.open(folder / "ratings.gz", "wt") as f:
            f.write("/works/OL1W\t\\N\t5\t2026-01-01\n")
        build(folder, folder / "books.db")
        cls.folder = folder
        cls.index = BookIndex(folder / "books.db")

    @classmethod
    def tearDownClass(cls):
        cls.index.close()
        cls.tmp.cleanup()

    def first(self, query):
        books = self.index.search(query)
        self.assertTrue(books, f"nothing found for {query!r}")
        return books[0]

    def test_misspelled_searches(self):
        for query, title in [
            ("peranesi", "Piranesi"),
            ("piranesi clark", "Piranesi"),
            ("project hale mary", "Project Hail Mary"),
            ("tolken hobbit", "The Hobbit"),
            ("handmaids tale", "The Handmaid's Tale"),
            ("norwegain wood murakami", "Norwegian Wood"),
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.first(query).title, title)

    def test_initials_match_full_names(self):
        self.assertEqual(self.first("s clarke piranesi").title, "Piranesi")
        self.assertEqual(self.first("norwegian wood h murakami").title, "Norwegian Wood")

    def test_author_search_puts_their_popular_books_first(self):
        self.assertEqual(self.first("susanna clarke").title, "Piranesi")

    def test_unfinished_word(self):
        self.assertEqual(self.first("pirane").title, "Piranesi")

    def test_one_wrong_word_is_forgiven(self):
        self.assertEqual(self.first("hobbit tolkien zzzzzz").title, "The Hobbit")

    def test_translated_title_and_author_are_shown_in_latin_letters(self):
        book = self.first("norwegian wood")
        self.assertEqual(book.title, "Norwegian Wood")
        self.assertEqual(book.authors, ["Haruki Murakami (村上春樹)"])
        self.assertEqual(book.year, 1989)

    def test_cover_falls_back_to_an_edition(self):
        self.assertEqual(self.first("piranesi").cover, 11)
        self.assertEqual(self.first("project hail mary").cover, 22)

    def test_merged_records_count_towards_the_kept_book(self):
        book = self.first("hobbit")
        self.assertEqual((book.olid, book.readers), ("OL5W", 60))

    def test_books_without_readers_are_left_out(self):
        self.assertEqual(self.index.search("nobody has shelved this"), [])

    def test_rebuild_keeps_the_previous_index(self):
        out = self.folder / "live.db"
        out.write_bytes((self.folder / "books.db").read_bytes())
        build(self.folder, out, self.folder / "old")
        self.assertEqual(book_count(self.folder / "old" / "previous.db"), 6)

    def test_a_much_smaller_index_is_refused(self):
        out = self.folder / "guarded.db"
        out.write_bytes(b"current")
        with (
            mock.patch("betterreads.build_index.book_count", side_effect=[6, 100]),
            self.assertRaises(CheckFailed),
        ):
            build(self.folder, out)
        self.assertEqual(out.read_bytes(), b"current")

    def test_odd_input_is_safe(self):
        for query in ["", "   ", "!!!", '"', 'a" OR "b', "NEAR(", "the", "*", "x" * 5000]:
            with self.subTest(query=query[:20]):
                self.index.search(query)


class TextTest(unittest.TestCase):
    def test_tokens_drop_accents_and_apostrophes(self):
        self.assertEqual(tokens("Gabriel García Márquez’s"), ["gabriel", "garcia", "marquezs"])

    def test_edit_distance_counts_a_swap_once(self):
        self.assertEqual(edit_distance("teh", "the", 2), 1)
        self.assertEqual(edit_distance("hale", "hail", 2), 2)
        self.assertEqual(edit_distance("short", "completely", 2), 3)

    def test_shown_title(self):
        for own, editions, shown in [
            ("Dune", [("Dune", 1), ("Dune (Deluxe)", 1), ("Dune (Deluxe)", 1)], "Dune"),
            ("Het Achterhuis", [("The Diary of a Young Girl", 1)] * 2, "The Diary of a Young Girl"),
            ("Het Achterhuis", [("Mislabelled", 1)], "Het Achterhuis"),
            ("海辺のカフカ", [("Kafka on the Shore", 1), ("Kafka", 0)], "Kafka on the Shore"),
            ("NORWEGIAN WOOD", [("Norwegian Wood", 1)], "Norwegian Wood"),
            ("Untranslated", [], "Untranslated"),
            ("Emma", [("Emma", 1)] + [("Emma (Penguin Classics)", 1)] * 5, "Emma"),
            (
                "The Psychology of Everyday Things",
                [("The Psychology of Everyday Things", e) for e in (1, 1, 0, 0)]
                + [("The Design of Everyday Things", 1)] * 7,
                "The Design of Everyday Things",
            ),
        ]:
            with self.subTest(own=own):
                self.assertEqual(choose_titles(own, editions)[0], shown)

    def test_author_capitals_are_calmed(self):
        self.assertEqual(author_name({"name": "MURAKAMI Haruki"}), "Murakami Haruki")
        self.assertEqual(author_name({"name": "J.R.R. Tolkien III"}), "J.R.R. Tolkien III")

    def test_author_without_a_latin_name_is_kept(self):
        self.assertEqual(author_name({"name": "村上春樹"}), "村上春樹")
        self.assertEqual(author_name({"name": "村上春樹", "alternate_names": ["usa"]}), "村上春樹")


if __name__ == "__main__":
    unittest.main()
