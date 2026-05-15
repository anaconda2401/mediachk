"""
mediachk.core.scanner
=====================
Core filesystem scanning engine for bit-rot detection.

SOLID Design Note
-----------------
This module has **zero** UI dependencies (no ``rich``, no ``typer``).
All terminal output is delegated to the caller via three optional callbacks:

- ``file_progress_cb(rel_path: str)`` — called once per file discovered.
- ``hash_progress_cb(bytes_read: int)`` — called once per hash chunk read.
- ``log_cb(level: str, message: str)`` — called for notable events (bit-rot
  detection, intentional modification notices). The CLI wires this to
  ``console.print``; unit tests can wire it to a list collector.

This separation means the engine can be driven from a GUI, a web API, or a
test harness without modification.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable, Optional, Set

from mediachk.core.hasher import compute_sha256
from mediachk.data.database import ArchiveDatabase, TrustState

__all__ = ["MediaScanner", "DEFAULT_EXTENSIONS"]

log = logging.getLogger(__name__)

DEFAULT_EXTENSIONS: Set[str] = {
    ".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv",
    ".jpg", ".jpeg", ".png", ".raw", ".cr2", ".nef",
    ".zip", ".rar", ".7z",
}

# Timestamp tolerance: filesystem round-trips (NTFS → ext4 copy, FAT32, samba)
# can silently lose nanosecond precision. Files that differ by less than this
# threshold are treated as *not* mtime-changed.
_MTIME_TOLERANCE_SECONDS: float = 1.0


class MediaScanner:
    """
    Walks a directory tree and classifies every tracked media file according to
    the five-state trust model defined in :class:`~mediachk.data.database.TrustState`.

    State Machine
    -------------
    For each file encountered on disk:

    - **Scenario A — New file**: not in DB → hash it → store as VERIFIED.
    - **Scenario B — Metadata changed** (size or mtime outside tolerance):
        - Fast mode: mark MODIFIED (trust OS metadata, skip hash).
        - Deep mode: re-hash → new baseline → store as VERIFIED.
    - **Scenario C — Metadata unchanged** (the bit-rot zone):
        - Fast mode: preserve existing CORRUPTED state or promote to VERIFIED.
        - Deep mode: re-hash → compare → VERIFIED or CORRUPTED.

    Files present in the DB but absent from the walk are marked MISSING.
    """

    __slots__ = ("db", "base_dir", "extensions")

    def __init__(
        self,
        db: ArchiveDatabase,
        base_dir: Path | str,
        extensions: Set[str] = DEFAULT_EXTENSIONS,
    ) -> None:
        self.db: ArchiveDatabase = db
        self.base_dir: Path = Path(base_dir).resolve()
        self.extensions: Set[str] = {ext.lower() for ext in extensions}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run_scan(
        self,
        fast_mode: bool = False,
        file_progress_cb: Optional[Callable[[str], None]] = None,
        hash_progress_cb: Optional[Callable[[int], None]] = None,
        log_cb: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        """
        Execute a full scan of :attr:`base_dir`.

        Args:
            fast_mode:        If ``True``, trust OS metadata for unmodified files
                              and skip SHA-256 re-hashing (fast but misses bit rot).
                              If ``False`` (default), re-hash every file whose
                              metadata matches the stored baseline (catches bit rot).
            file_progress_cb: ``callback(rel_path)`` — fired once per eligible file.
                              Use to update a progress bar description.
            hash_progress_cb: ``callback(bytes_read)`` — fired once per hash chunk.
                              Use to advance a bytes-transferred counter.
            log_cb:           ``callback(level, message)`` — fired for notable events
                              (bit-rot detection, intentional modifications). Level is
                              one of ``"info"``, ``"warning"``, ``"error"``.
                              Defaults to the stdlib ``logging`` module if omitted.
        """
        if not self.base_dir.exists():
            log.error("Target directory does not exist: %s", self.base_dir)
            return

        found_relative_paths: Set[str] = set()

        for root, dirs, files in os.walk(self.base_dir):
            # Prune the shadow directory from the walk so we never hash our own
            # DB or parity files.
            if ".mediachk" in dirs:
                dirs.remove(".mediachk")

            for file_name in files:
                file_path = Path(root) / file_name

                if file_path.suffix.lower() not in self.extensions:
                    continue

                try:
                    rel_path = file_path.relative_to(self.base_dir).as_posix()
                except ValueError:
                    continue

                found_relative_paths.add(rel_path)

                if file_progress_cb is not None:
                    file_progress_cb(rel_path)

                self._process_file(file_path, rel_path, fast_mode, hash_progress_cb, log_cb)

        self._reconcile_missing_files(found_relative_paths)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _process_file(
        self,
        abs_path: Path,
        rel_path: str,
        fast_mode: bool,
        hash_progress_cb: Optional[Callable[[int], None]],
        log_cb: Optional[Callable[[str, str], None]],
    ) -> None:
        """Classify a single file and persist the result to the database."""
        try:
            stat = abs_path.stat()
            current_size: int = stat.st_size
            current_mtime: float = stat.st_mtime
        except OSError as exc:
            log.error("Could not read file stats for %s: %s", rel_path, exc)
            self.db.update_state(rel_path, TrustState.UNVERIFIED)
            return

        db_record = self.db.get_file(rel_path)

        # --- Scenario A: Brand-new file ---
        if db_record is None:
            new_hash = compute_sha256(abs_path, progress_callback=hash_progress_cb)
            if new_hash:
                self.db.upsert_file(rel_path, current_size, current_mtime, new_hash, TrustState.VERIFIED)
            else:
                self.db.upsert_file(rel_path, current_size, current_mtime, None, TrustState.UNVERIFIED)
            return

        # --- Scenario B: Metadata changed (intentional edit check) ---
        size_changed: bool = current_size != db_record["file_size"]
        mtime_diff: float = abs(current_mtime - db_record["mtime"])
        mtime_changed: bool = mtime_diff > _MTIME_TOLERANCE_SECONDS

        if size_changed or mtime_changed:
            if fast_mode:
                # Trust the OS: record the modification, carry forward old hash.
                self.db.upsert_file(
                    rel_path,
                    current_size,
                    current_mtime,
                    db_record.get("sha256_hash"),
                    TrustState.MODIFIED,
                )
            else:
                msg = (
                    f"[*] {rel_path} appears modified "
                    f"(size_changed={size_changed}, mtime_diff={mtime_diff:.2f}s). "
                    "Re-hashing to establish new baseline."
                )
                self._emit(log_cb, "info", msg)
                new_hash = compute_sha256(abs_path, progress_callback=hash_progress_cb)
                if new_hash:
                    self.db.upsert_file(rel_path, current_size, current_mtime, new_hash, TrustState.VERIFIED)
                else:
                    self.db.update_state(rel_path, TrustState.UNVERIFIED)
            return

        # --- Scenario C: Metadata unchanged — the silent bit-rot zone ---
        if fast_mode:
            # Metadata matches → trust it. Preserve an already-CORRUPTED verdict.
            if db_record.get("trust_state") == TrustState.CORRUPTED.value:
                self.db.update_state(rel_path, TrustState.CORRUPTED)
            else:
                self.db.update_state(rel_path, TrustState.VERIFIED)
        else:
            current_hash = compute_sha256(abs_path, progress_callback=hash_progress_cb)
            if not current_hash:
                self.db.update_state(rel_path, TrustState.UNVERIFIED)
            elif current_hash == db_record["sha256_hash"]:
                self.db.update_state(rel_path, TrustState.VERIFIED)
            else:
                msg = f"[!] BIT ROT DETECTED: {rel_path} hash mismatch — file is corrupted!"
                self._emit(log_cb, "error", msg)
                self.db.update_state(rel_path, TrustState.CORRUPTED)

    def _reconcile_missing_files(self, found_paths: Set[str]) -> None:
        """
        Mark any DB-tracked path that was not found during the walk as MISSING.

        This catches files that were deleted, renamed, or are on an offline
        drive without triggering a false CORRUPTED verdict.
        """
        db_paths: Set[str] = self.db.get_all_paths()
        missing_paths = db_paths - found_paths
        for missing_path in missing_paths:
            current_record = self.db.get_file(missing_path)
            if current_record and current_record["trust_state"] != TrustState.MISSING.value:
                self.db.update_state(missing_path, TrustState.MISSING)

    @staticmethod
    def _emit(
        log_cb: Optional[Callable[[str, str], None]],
        level: str,
        message: str,
    ) -> None:
        """
        Route a notable event to the caller-supplied callback or fall back to
        stdlib logging if no callback was provided.

        Args:
            log_cb:  Optional caller-supplied ``(level, message)`` callback.
            level:   Severity string: ``"info"``, ``"warning"``, or ``"error"``.
            message: Human-readable event description.
        """
        if log_cb is not None:
            log_cb(level, message)
        else:
            getattr(log, level, log.info)(message)
