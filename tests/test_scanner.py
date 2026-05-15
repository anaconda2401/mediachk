"""
tests/test_scanner.py
=====================
Unit tests for :mod:`mediachk.core.scanner`.

These tests drive the five-state trust-state machine without touching the
filesystem at scale.  All console/rich output is intercepted via the
``log_cb`` callback, allowing assertions on engine messages without any
terminal dependency.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import List, Tuple , Callable

import pytest

from mediachk.core.scanner import MediaScanner
from mediachk.data.database import ArchiveDatabase, TrustState


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_scanner(db: ArchiveDatabase, base_dir: Path) -> MediaScanner:
    """Create a scanner restricted to .mp4 files only."""
    return MediaScanner(db, base_dir, extensions={".mp4"})


def _collect_logs() -> Tuple[
    List[Tuple[str, str]],
    Callable[[str, str], None]
]:
    """Return a (log_store, callback) pair for asserting engine messages."""
    store: List[Tuple[str, str]] = []

    def cb(level: str, message: str) -> None:
        store.append((level, message))

    return store, cb


# ---------------------------------------------------------------------------
# Scenario A — New file
# ---------------------------------------------------------------------------


class TestScenarioA:
    def test_new_file_is_verified(self, tmp_db: ArchiveDatabase, tmp_path: Path) -> None:
        """A file not in the DB should be hashed and stored as VERIFIED."""
        f = tmp_path / "new.mp4"
        f.write_bytes(os.urandom(1024))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)

        record = tmp_db.get_file("new.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.VERIFIED.value
        assert record["sha256_hash"] is not None

    def test_new_file_fast_mode_still_hashed(self, tmp_db: ArchiveDatabase, tmp_path: Path) -> None:
        """Fast mode should not skip hashing for brand-new files (Scenario A)."""
        f = tmp_path / "brand_new.mp4"
        f.write_bytes(os.urandom(1024))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=True)

        record = tmp_db.get_file("brand_new.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.VERIFIED.value


# ---------------------------------------------------------------------------
# Scenario B — Intentional modification
# ---------------------------------------------------------------------------


class TestScenarioB:
    def test_size_change_deep_mode_re_baselines(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """A file whose size changed should be re-hashed and stored as VERIFIED in deep mode."""
        f = tmp_path / "modified.mp4"
        f.write_bytes(os.urandom(512))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)

        # Grow the file
        f.write_bytes(os.urandom(1024))

        logs, cb = _collect_logs()
        scanner.run_scan(fast_mode=False, log_cb=cb)

        record = tmp_db.get_file("modified.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.VERIFIED.value
        assert any("modified" in msg.lower() for _, msg in logs)

    def test_size_change_fast_mode_marks_modified(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """Fast mode should record a size change as MODIFIED without re-hashing."""
        f = tmp_path / "fastmod.mp4"
        f.write_bytes(os.urandom(512))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)

        f.write_bytes(os.urandom(2048))  # different size
        scanner.run_scan(fast_mode=True)

        record = tmp_db.get_file("fastmod.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.MODIFIED.value


# ---------------------------------------------------------------------------
# Scenario C — Silent bit rot (metadata unchanged, hash differs)
# ---------------------------------------------------------------------------


class TestScenarioC:
    def _inject_bit_rot(self, file_path: Path) -> None:
        """Flip one byte and restore the original timestamp (classic bit-rot simulation)."""
        stat = file_path.stat()
        data = bytearray(file_path.read_bytes())
        data[len(data) // 2] ^= 0xFF
        file_path.write_bytes(data)
        os.utime(file_path, (stat.st_atime, stat.st_mtime))

    def test_deep_scan_detects_bit_rot(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """Deep scan must detect a hash mismatch even when size/mtime are unchanged."""
        f = tmp_path / "bitrot.mp4"
        f.write_bytes(os.urandom(4096))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)

        self._inject_bit_rot(f)

        logs, cb = _collect_logs()
        scanner.run_scan(fast_mode=False, log_cb=cb)

        record = tmp_db.get_file("bitrot.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.CORRUPTED.value
        assert any("BIT ROT" in msg.upper() for _, msg in logs)

    def test_fast_scan_does_not_detect_bit_rot(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """Fast scan must NOT re-hash — it should trust metadata and report VERIFIED."""
        f = tmp_path / "silent.mp4"
        f.write_bytes(os.urandom(4096))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)

        self._inject_bit_rot(f)
        scanner.run_scan(fast_mode=True)

        record = tmp_db.get_file("silent.mp4")
        assert record is not None
        # Fast scan trusts metadata → should remain VERIFIED (not detect corruption)
        assert record["trust_state"] == TrustState.VERIFIED.value

    def test_fast_scan_preserves_corrupted_state(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """If a file is already CORRUPTED, a fast scan must not promote it to VERIFIED."""
        f = tmp_path / "known_bad.mp4"
        f.write_bytes(os.urandom(512))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)

        # Force it into CORRUPTED state in the DB
        tmp_db.update_state("known_bad.mp4", TrustState.CORRUPTED)

        scanner.run_scan(fast_mode=True)

        record = tmp_db.get_file("known_bad.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.CORRUPTED.value


# ---------------------------------------------------------------------------
# Missing file reconciliation
# ---------------------------------------------------------------------------


class TestMissingReconciliation:
    def test_deleted_file_is_marked_missing(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """A file deleted between scans must be recorded as MISSING, not CORRUPTED."""
        f = tmp_path / "soon_gone.mp4"
        f.write_bytes(os.urandom(256))

        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False)
        assert tmp_db.get_file("soon_gone.mp4")["trust_state"] == TrustState.VERIFIED.value

        f.unlink()
        scanner.run_scan(fast_mode=False)

        record = tmp_db.get_file("soon_gone.mp4")
        assert record is not None
        assert record["trust_state"] == TrustState.MISSING.value

    def test_shadow_dir_is_not_scanned(self, tmp_db: ArchiveDatabase, nested_media_dir: Path) -> None:
        """Files inside .mediachk/ must be excluded from the scan entirely."""
        scanner = _make_scanner(tmp_db, nested_media_dir)
        scanner.run_scan(fast_mode=False)

        all_paths = tmp_db.get_all_paths()
        assert not any(".mediachk" in p for p in all_paths)


# ---------------------------------------------------------------------------
# log_cb decoupling
# ---------------------------------------------------------------------------


class TestLogCb:
    def test_no_callback_does_not_raise(
        self, tmp_db: ArchiveDatabase, tmp_path: Path
    ) -> None:
        """Running without a log_cb must fall back to stdlib logging silently."""
        f = tmp_path / "quiet.mp4"
        f.write_bytes(os.urandom(256))
        scanner = _make_scanner(tmp_db, tmp_path)
        scanner.run_scan(fast_mode=False, log_cb=None)  # must not raise
