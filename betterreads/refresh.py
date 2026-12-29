"""Monthly refresh: download new Open Library files and rebuild the search index.

    python -m betterreads.refresh /archive /data/search.db

Safe to run at any time. It does nothing if there is no newer data, and the
live index is replaced only once the new one has passed its checks.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import build_index, download

MARKER = ".betterreads"


def months(folder: Path) -> str:
    return " ".join((folder / f"{name}.month").read_text() for name in sorted(download.FILES))


def refresh(archive: Path, index: Path) -> bool:
    """Returns True if a new index was put in place."""
    if not (archive / MARKER).exists():
        # An unmounted NAS looks like an empty folder. Without this check the
        # downloads would quietly fill the server's own disk.
        raise FileNotFoundError(
            f"{archive / MARKER} is missing. Check that the archive is mounted; "
            "on first use, create that empty file."
        )
    folder = archive / "open-library"
    folder.mkdir(exist_ok=True)
    for name in download.FILES:
        download.fetch(name, folder)
    done = folder / "indexed.month"
    current = months(folder)
    if index.exists() and done.exists() and done.read_text() == current:
        print("The index already uses the newest files")
        return False
    build_index.build(folder, index, previous=archive / "index-builds")
    done.write_text(current)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("archive", type=Path, help="NAS folder holding open-library/")
    parser.add_argument("index", type=Path, help="live index file, on a local disk")
    args = parser.parse_args()
    try:
        refresh(args.archive, args.index)
    except (OSError, build_index.CheckFailed, RuntimeError) as error:
        sys.exit(f"Refresh stopped: {error}")


if __name__ == "__main__":
    main()
