import tempfile
import unittest
from pathlib import Path
from unittest import mock

from betterreads import refresh


class RefreshTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name)
        self.index = self.archive / "search.db"
        self.month = "2026-11-30"

        def fetch(name, folder):
            (folder / f"{name}.month").write_text(self.month)

        def build(folder, out, previous):
            out.write_text("index")

        for patch in (
            mock.patch.object(refresh.download, "fetch", side_effect=fetch),
            mock.patch.object(refresh.build_index, "build", side_effect=build),
            mock.patch("builtins.print"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_stops_if_the_nas_is_not_mounted(self):
        with self.assertRaises(FileNotFoundError):
            refresh.refresh(self.archive, self.index)
        self.assertFalse((self.archive / "open-library").exists())

    def test_builds_only_when_there_is_newer_data(self):
        (self.archive / refresh.MARKER).touch()
        self.assertTrue(refresh.refresh(self.archive, self.index))
        self.assertFalse(refresh.refresh(self.archive, self.index))
        self.month = "2026-12-31"
        self.assertTrue(refresh.refresh(self.archive, self.index))


if __name__ == "__main__":
    unittest.main()
