"""
mediachk.data.database
======================
SQLite data-access layer for the mediachk archive database.

All path values stored in the database use POSIX-style forward slashes to
guarantee cross-platform portability when moving a database between OSes.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

__all__ = ["TrustState", "ArchiveDatabase"]

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain model
# ---------------------------------------------------------------------------


class TrustState(str, Enum):
    """Represents the verified integrity state of a tracked media file."""

    UNVERIFIED = "UNVERIFIED"
    """Newly discovered file — size & mtime recorded, SHA-256 not yet taken."""

    VERIFIED = "VERIFIED"
    """SHA-256 matches the stored baseline: file is healthy."""

    MODIFIED = "MODIFIED"
    """Size or mtime changed — intentional edit, new baseline pending."""

    CORRUPTED = "CORRUPTED"
    """Size/mtime unchanged but SHA-256 diverged — silent bit rot detected."""

    MISSING = "MISSING"
    """File no longer present on disk — deleted or drive offline."""

    RECOVERABLE = "RECOVERABLE"
    """Corrupted, but PAR2 parity data is available for repair."""


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


class ArchiveDatabase:
    """
    Thin wrapper around an SQLite database that stores per-file integrity
    metadata for every tracked media file.

    Each method opens and closes its own connection.  Connection pooling is
    intentionally avoided: SQLite in WAL mode handles concurrent reads safely,
    and mediachk is a single-process CLI tool, so pooling adds complexity with
    no measurable benefit.
    """

    def __init__(self, db_path: Path | str) -> None:
        self.db_path: Path = Path(db_path)
        self._init_schema()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_connection(self) -> sqlite3.Connection:
        """Opens and returns a configured SQLite connection."""
        conn = sqlite3.connect(self.db_path)
        # Row objects behave like dicts: row["column_name"] works.
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        """Idempotent schema bootstrap — safe to call on every startup."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS MediaFiles (
                    relative_path TEXT PRIMARY KEY,
                    sha256_hash   TEXT,
                    file_size     INTEGER,
                    mtime         REAL,
                    last_verified REAL,
                    trust_state   TEXT
                )
                """
            )
            # Index on trust_state powers fast queries like "find all CORRUPTED".
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_trust_state
                ON MediaFiles(trust_state)
                """
            )
            conn.commit()

    def _normalize_path(self, rel_path: Path | str) -> str:
        """
        Coerces a path to a POSIX forward-slash string.

        This is the single point where Windows backslashes are normalised before
        any value touches the database, ensuring the same DB is readable on any OS.
        """
        return Path(rel_path).as_posix()

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def upsert_file(
        self,
        rel_path: Path | str,
        file_size: int,
        mtime: float,
        sha256_hash: Optional[str] = None,
        state: TrustState = TrustState.UNVERIFIED,
    ) -> None:
        """
        Insert a new file record or update every column of an existing one.

        Args:
            rel_path:    File path relative to the managed root, any separator.
            file_size:   Current size in bytes.
            mtime:       Current modification timestamp (``st_mtime`` float).
            sha256_hash: Hex-digest of the SHA-256 hash, or ``None`` if not yet
                         computed.
            state:       Initial / updated :class:`TrustState`.

        Raises:
            sqlite3.DatabaseError: On unexpected database-level failures.
        """
        norm_path = self._normalize_path(rel_path)
        current_time = time.time()

        try:
            with self._get_connection() as conn:
                conn.execute(
                    """
                    INSERT INTO MediaFiles
                        (relative_path, sha256_hash, file_size, mtime, last_verified, trust_state)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(relative_path) DO UPDATE SET
                        sha256_hash   = excluded.sha256_hash,
                        file_size     = excluded.file_size,
                        mtime         = excluded.mtime,
                        last_verified = excluded.last_verified,
                        trust_state   = excluded.trust_state
                    """,
                    (norm_path, sha256_hash, file_size, mtime, current_time, state.value),
                )
                conn.commit()
        except sqlite3.IntegrityError as exc:
            # Should be unreachable given ON CONFLICT clause, but log defensively.
            log.error("Integrity error upserting %s: %s", norm_path, exc)
            raise
        except sqlite3.DatabaseError as exc:
            log.error("Database error upserting %s: %s", norm_path, exc)
            raise

    def get_file(self, rel_path: Path | str) -> Optional[Dict[str, Any]]:
        """
        Retrieve a single file's full metadata record.

        Args:
            rel_path: File path relative to the managed root.

        Returns:
            A dict of all columns, or ``None`` if the path is not tracked.
        """
        norm_path = self._normalize_path(rel_path)
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM MediaFiles WHERE relative_path = ?", (norm_path,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_state(self, rel_path: Path | str, state: TrustState) -> None:
        """
        Fast trust-state toggle — updates only ``trust_state`` and
        ``last_verified`` without touching the hash or file metadata.

        Args:
            rel_path: File path relative to the managed root.
            state:    The new :class:`TrustState` to persist.
        """
        norm_path = self._normalize_path(rel_path)
        with self._get_connection() as conn:
            conn.execute(
                """
                UPDATE MediaFiles
                SET trust_state   = ?,
                    last_verified = ?
                WHERE relative_path = ?
                """,
                (state.value, time.time(), norm_path),
            )
            conn.commit()

    def get_files_by_state(self, state: TrustState) -> List[Dict[str, Any]]:
        """
        Return all tracked files currently in a given trust state.

        Args:
            state: The :class:`TrustState` to filter by.

        Returns:
            A list of row dicts (may be empty).
        """
        with self._get_connection() as conn:
            cursor = conn.execute(
                "SELECT * FROM MediaFiles WHERE trust_state = ?", (state.value,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_all_paths(self) -> Set[str]:
        """
        Return the set of all relative paths currently tracked in the database.

        Used by the scanner to detect files that have disappeared from disk
        (i.e., set-difference between DB and filesystem walk).

        Returns:
            Set of POSIX-normalised relative path strings.
        """
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT relative_path FROM MediaFiles")
            return {row["relative_path"] for row in cursor.fetchall()}
