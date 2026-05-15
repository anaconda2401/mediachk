"""
tests/test_database.py
======================
Unit tests for :mod:`mediachk.data.database`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mediachk.data.database import ArchiveDatabase, TrustState


# ---------------------------------------------------------------------------
# upsert_file / get_file round-trip
# ---------------------------------------------------------------------------


class TestUpsertAndGet:
    def test_insert_new_record(self, tmp_db: ArchiveDatabase) -> None:
        tmp_db.upsert_file("clip.mp4", file_size=500, mtime=1.0, sha256_hash="aabbcc")
        record = tmp_db.get_file("clip.mp4")
        assert record is not None
        assert record["sha256_hash"] == "aabbcc"
        assert record["file_size"] == 500
        assert record["trust_state"] == TrustState.UNVERIFIED.value

    def test_upsert_updates_existing_record(self, tmp_db: ArchiveDatabase) -> None:
        tmp_db.upsert_file("clip.mp4", file_size=500, mtime=1.0, sha256_hash="old")
        tmp_db.upsert_file("clip.mp4", file_size=999, mtime=2.0, sha256_hash="new", state=TrustState.VERIFIED)
        record = tmp_db.get_file("clip.mp4")
        assert record is not None
        assert record["sha256_hash"] == "new"
        assert record["file_size"] == 999
        assert record["trust_state"] == TrustState.VERIFIED.value

    def test_get_file_returns_none_for_unknown_path(self, tmp_db: ArchiveDatabase) -> None:
        assert tmp_db.get_file("does_not_exist.mp4") is None

    def test_path_normalisation_posix(self, tmp_db: ArchiveDatabase) -> None:
        """Windows backslash paths must be normalised to forward slashes."""
        tmp_db.upsert_file(r"folder\sub\video.mp4", file_size=1, mtime=0.0)
        # Both lookup styles should hit the same record.
        assert tmp_db.get_file("folder/sub/video.mp4") is not None

    def test_upsert_none_hash(self, tmp_db: ArchiveDatabase) -> None:
        """Inserting with a None hash must not raise."""
        tmp_db.upsert_file("clip.mp4", file_size=1, mtime=0.0, sha256_hash=None)
        record = tmp_db.get_file("clip.mp4")
        assert record is not None
        assert record["sha256_hash"] is None


# ---------------------------------------------------------------------------
# update_state
# ---------------------------------------------------------------------------


class TestUpdateState:
    def test_state_transition(self, populated_db: ArchiveDatabase) -> None:
        populated_db.update_state("folder/video.mp4", TrustState.CORRUPTED)
        record = populated_db.get_file("folder/video.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.CORRUPTED.value

    def test_update_state_updates_last_verified(self, tmp_db: ArchiveDatabase) -> None:
        import time
        tmp_db.upsert_file("v.mp4", file_size=1, mtime=0.0, sha256_hash="x")
        before = time.time()
        tmp_db.update_state("v.mp4", TrustState.VERIFIED)
        record = tmp_db.get_file("v.mp4")
        assert record is not None
        assert record["last_verified"] >= before


# ---------------------------------------------------------------------------
# get_files_by_state
# ---------------------------------------------------------------------------


class TestGetFilesByState:
    def test_returns_correct_subset(self, populated_db: ArchiveDatabase) -> None:
        verified = populated_db.get_files_by_state(TrustState.VERIFIED)
        corrupted = populated_db.get_files_by_state(TrustState.CORRUPTED)
        assert len(verified) == 1
        assert len(corrupted) == 1
        assert verified[0]["relative_path"] == "folder/video.mp4"
        assert corrupted[0]["relative_path"] == "folder/broken.mp4"

    def test_returns_empty_list_for_absent_state(self, populated_db: ArchiveDatabase) -> None:
        missing = populated_db.get_files_by_state(TrustState.MISSING)
        assert missing == []


# ---------------------------------------------------------------------------
# get_all_paths
# ---------------------------------------------------------------------------


class TestGetAllPaths:
    def test_returns_all_tracked_paths(self, populated_db: ArchiveDatabase) -> None:
        paths = populated_db.get_all_paths()
        assert "folder/video.mp4" in paths
        assert "folder/broken.mp4" in paths

    def test_empty_db_returns_empty_set(self, tmp_db: ArchiveDatabase) -> None:
        assert tmp_db.get_all_paths() == set()
