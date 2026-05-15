"""
tests/conftest.py
=================
Shared pytest fixtures for the mediachk test suite.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mediachk.data.database import ArchiveDatabase, TrustState


# ---------------------------------------------------------------------------
# Database fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def tmp_db(tmp_path: Path) -> ArchiveDatabase:
    """Return an :class:`ArchiveDatabase` backed by a temporary file."""
    return ArchiveDatabase(tmp_path / "test.db")


@pytest.fixture
def populated_db(tmp_db: ArchiveDatabase) -> ArchiveDatabase:
    """Return a database pre-seeded with one VERIFIED and one CORRUPTED record."""
    tmp_db.upsert_file(
        "folder/video.mp4",
        file_size=1024,
        mtime=1_700_000_000.0,
        sha256_hash="abc123",
        state=TrustState.VERIFIED,
    )
    tmp_db.upsert_file(
        "folder/broken.mp4",
        file_size=2048,
        mtime=1_700_000_001.0,
        sha256_hash="deadbeef",
        state=TrustState.CORRUPTED,
    )
    return tmp_db


# ---------------------------------------------------------------------------
# Filesystem fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    """
    Return a temporary directory that mimics a real media folder.

    Structure::

        <tmp_path>/
        └── video.mp4   (1 MB of pseudo-random bytes)
    """
    media_file = tmp_path / "video.mp4"
    media_file.write_bytes(os.urandom(1024 * 1024))  # 1 MB
    return tmp_path


@pytest.fixture
def nested_media_dir(tmp_path: Path) -> Path:
    """
    Return a temporary directory with nested media files and a shadow dir.

    Structure::

        <tmp_path>/
        ├── a.mp4
        ├── sub/
        │   └── b.mkv
        └── .mediachk/       ← should be ignored by the scanner
            └── ignored.mp4
    """
    (tmp_path / "a.mp4").write_bytes(os.urandom(512))
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.mkv").write_bytes(os.urandom(512))

    shadow = tmp_path / ".mediachk"
    shadow.mkdir()
    (shadow / "ignored.mp4").write_bytes(os.urandom(512))

    return tmp_path
