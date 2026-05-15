"""
tests/test_hasher.py
====================
Unit tests for :mod:`mediachk.core.hasher`.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import List

import pytest

from mediachk.core.hasher import compute_sha256


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_bytes(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestComputeSha256:
    def test_known_hash(self, tmp_path: Path) -> None:
        """compute_sha256 must return the correct SHA-256 hex digest."""
        data = b"mediachk-integrity-test-payload"
        expected = hashlib.sha256(data).hexdigest()
        f = _write_bytes(tmp_path / "sample.mp4", data)
        assert compute_sha256(f) == expected

    def test_returns_none_on_missing_file(self, tmp_path: Path) -> None:
        """A path that does not exist must return None (not raise)."""
        result = compute_sha256(tmp_path / "ghost.mp4")
        assert result is None

    def test_progress_callback_receives_all_bytes(self, tmp_path: Path) -> None:
        """The progress callback must be called with every chunk, totalling the file size."""
        data = os.urandom(200_000)  # 200 KB — forces multiple chunks at 64 KB default
        f = _write_bytes(tmp_path / "large.mp4", data)

        accumulated: List[int] = []
        compute_sha256(f, progress_callback=accumulated.append)

        assert sum(accumulated) == len(data)

    def test_progress_callback_not_called_on_error(self, tmp_path: Path) -> None:
        """Callback must never fire when the file cannot be opened."""
        calls: List[int] = []
        compute_sha256(tmp_path / "nonexistent.mp4", progress_callback=calls.append)
        assert calls == []

    def test_custom_chunk_size(self, tmp_path: Path) -> None:
        """Hash result must be identical regardless of chunk_size."""
        data = os.urandom(300_000)
        f = _write_bytes(tmp_path / "chunked.mp4", data)
        expected = hashlib.sha256(data).hexdigest()
        assert compute_sha256(f, chunk_size=1024) == expected
        assert compute_sha256(f, chunk_size=1_000_000) == expected

    def test_empty_file(self, tmp_path: Path) -> None:
        """An empty file must hash to the well-known SHA-256 of an empty string."""
        f = _write_bytes(tmp_path / "empty.mp4", b"")
        expected = hashlib.sha256(b"").hexdigest()
        assert compute_sha256(f) == expected

    def test_accepts_str_path(self, tmp_path: Path) -> None:
        """compute_sha256 must accept a plain string path as well as a Path."""
        data = b"string-path-test"
        f = _write_bytes(tmp_path / "str.mp4", data)
        expected = hashlib.sha256(data).hexdigest()
        assert compute_sha256(str(f)) == expected
