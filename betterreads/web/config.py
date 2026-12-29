"""Settings, all read from BETTERREADS_* environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    # The search index lives apart from reader data, so it can be replaced
    # each month without touching anyone's shelves.
    index_path: Path
    # Optional bulk storage, such as a NAS folder. See archive.py.
    archive_dir: Path | None = None
    # Optional. Open Library allows 3 requests a second instead of 1 to apps
    # that say how to reach whoever runs them.
    contact: str = ""

    @classmethod
    def from_env(cls) -> Config:
        data = Path(os.environ.get("BETTERREADS_DATA", "data"))
        index = os.environ.get("BETTERREADS_INDEX")
        archive = os.environ.get("BETTERREADS_ARCHIVE")
        return cls(
            data_dir=data,
            index_path=Path(index) if index else data / "search.db",
            archive_dir=Path(archive) if archive else None,
            contact=os.environ.get("BETTERREADS_CONTACT", "").strip(),
        )

    @property
    def database(self) -> Path:
        return self.data_dir / "betterreads.db"

    @property
    def covers_dir(self) -> Path:
        return self.data_dir / "covers"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"
