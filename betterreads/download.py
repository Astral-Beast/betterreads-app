"""Download the Open Library files that the search index is built from.

    python -m betterreads.download DOWNLOADS_FOLDER

Fetches about 19 GB. If it is interrupted, run it again to carry on from where
it stopped. Files already downloaded for the current month are kept.
"""

from __future__ import annotations

import argparse
import re
import time
import urllib.request
from pathlib import Path

URL = "https://openlibrary.org/data/ol_dump_{}_latest.txt.gz"
FILES = ("ratings", "redirects", "reading-log", "authors", "works", "editions")
HEADERS = {"User-Agent": "BetterReads (self-hosted book tracker)"}
CHUNK = 1 << 20
ATTEMPTS = 20


def open_url(url: str, start: int = 0):
    headers = dict(HEADERS)
    if start:
        headers["Range"] = f"bytes={start}-"
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60)


def look_up(name: str) -> tuple[str, int]:
    """The address and size of the newest version of a file."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            # The link redirects to a file whose name includes the date it was made.
            with open_url(URL.format(name)) as response:
                return response.url, int(response.headers["Content-Length"])
        except OSError as error:  # Open Library drops connections now and then
            print(f"{name}: {error}", flush=True)
            time.sleep(min(5 * attempt, 60))
    raise RuntimeError(f"{name}: could not reach Open Library after {ATTEMPTS} attempts")


def fetch(name: str, folder: Path) -> None:
    """Download one file, resuming a partial copy from the same month."""
    target = folder / f"{name}.gz"
    note = folder / f"{name}.month"
    url, size = look_up(name)
    found = re.search(r"\d{4}-\d\d-\d\d", url)
    if not found:
        raise RuntimeError(f"Unexpected download address: {url}")
    month = found[0]
    if (
        target.exists()
        and note.exists()
        and note.read_text() == month
        and target.stat().st_size == size
    ):
        print(f"{name}: already have {month}", flush=True)
        return

    partial = folder / f"{name}.{month}.partial"
    for old in folder.glob(f"{name}.*.partial"):
        if old != partial:
            old.unlink()

    print(f"{name}: downloading {size / 1e9:.1f} GB from {month}", flush=True)
    failures = 0
    while (have := partial.stat().st_size if partial.exists() else 0) < size:
        try:
            with open_url(url, have) as response:
                resumed = response.status == 206
                with partial.open("ab" if resumed else "wb") as out:
                    while chunk := response.read(CHUNK):
                        out.write(chunk)
        except OSError as error:
            print(f"{name}: {error}", flush=True)
        # Only give up after many tries in a row that fetched nothing.
        now = partial.stat().st_size if partial.exists() else 0
        failures = 0 if now > have else failures + 1
        if failures >= ATTEMPTS:
            raise RuntimeError(f"{name}: gave up after {ATTEMPTS} failed attempts")
        if now < size:
            time.sleep(min(5 * (failures + 1), 60))
    if partial.stat().st_size != size:
        partial.unlink()
        raise RuntimeError(f"{name}: the download has the wrong size, please run this again")
    partial.replace(target)
    note.write_text(month)
    print(f"{name}: done", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("downloads", type=Path, help="folder to keep the files in")
    folder = parser.parse_args().downloads
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        fetch(name, folder)


if __name__ == "__main__":
    main()
