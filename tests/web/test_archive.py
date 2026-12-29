import sqlite3
import threading
import zipfile

import httpx2
import pytest

from betterreads.web import archive as module
from betterreads.web.archive import MARKER, Archive
from betterreads.web.catalog import Catalog
from betterreads.web.config import Config
from betterreads.web.openlibrary import OpenLibrary


@pytest.fixture
def nas(tmp_path):
    root = tmp_path / "nas"
    root.mkdir()
    (root / MARKER).touch()
    return root


@pytest.fixture
def catalog(tmp_path, nas, library):
    config = Config(data_dir=tmp_path / "data", index_path=tmp_path / "x", archive_dir=nas)
    return Catalog(config, OpenLibrary(transport=httpx2.MockTransport(library)))


def test_full_size_covers_go_to_the_archive(catalog, nas, library):
    image = catalog.cover_image(11, "L")
    catalog.cover_image(11, "M")
    assert [p.name for p in (nas / "covers").iterdir()] == ["11-L.jpg"]
    assert [p.name for p in catalog.config.covers_dir.iterdir()] == ["11-M.jpg"]
    library.down = True
    assert catalog.cover_image(11, "L") == image


def test_unmounted_nas_is_left_alone(catalog, nas):
    (nas / MARKER).unlink()
    assert catalog.cover_image(11, "L")
    assert catalog.archive.back_up(catalog.config.database, catalog.config.uploads_dir) is None
    assert list(nas.iterdir()) == []


def test_a_hanging_nas_does_not_hold_up_pages(nas, monkeypatch):
    monkeypatch.setattr(module, "PATIENCE", 0.05)
    archive, release, calls = Archive(nas), threading.Event(), []

    def hang(root):
        calls.append(1)
        release.wait(5)

    assert archive._try(hang) is None
    assert archive._try(hang) is None and len(calls) == 1, "it is given a rest"
    assert not archive.online
    release.set()


def test_backup_holds_the_database_and_uploads(tmp_path, nas):
    database, uploads = tmp_path / "live.db", tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "a.jpg").write_bytes(b"image")
    db = sqlite3.connect(database)
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("CREATE TABLE t (x)")
    db.execute("INSERT INTO t VALUES (7)")
    db.commit()
    (nas / "backups").mkdir()
    for day in range(1, 21):
        (nas / "backups" / f"betterreads-2020-01-{day:02}.zip").touch()

    saved = Archive(nas).back_up(database, uploads)
    db.close()
    with zipfile.ZipFile(saved) as bundle:
        assert bundle.read("uploads/a.jpg") == b"image"
        bundle.extract("betterreads.db", tmp_path / "out")
    copy = sqlite3.connect(tmp_path / "out" / "betterreads.db")
    assert copy.execute("SELECT x FROM t").fetchall() == [(7,)]
    copy.close()
    assert len(list((nas / "backups").iterdir())) == module.KEEP_BACKUPS
    assert Archive(nas).back_up(database, uploads) is None, "once a day"
