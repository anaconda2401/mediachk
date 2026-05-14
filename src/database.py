import sqlite3
import time
from enum import Enum
from pathlib import Path
from typing import Optional, List, Dict, Any

# --- Trust State Definitions ---
class TrustState(str, Enum):
    UNVERIFIED = "UNVERIFIED"   # Newly scanned, size/mtime recorded, deep hash pending
    VERIFIED = "VERIFIED"       # SHA256 perfectly matches the DB
    MODIFIED = "MODIFIED"       # size/mtime changed (needs user confirmation to re-hash)
    CORRUPTED = "CORRUPTED"     # size/mtime might match, but SHA256 failed
    MISSING = "MISSING"         # File no longer exists on disk
    RECOVERABLE = "RECOVERABLE" # Corrupted, but parity data is available

# --- Database Core ---
class ArchiveDatabase:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self._init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        """Returns a configured SQLite connection."""
        conn = sqlite3.connect(self.db_path)
        # Return rows as dictionary-like objects instead of tuples
        conn.row_factory = sqlite3.Row 
        return conn

    def _init_schema(self):
        """Idempotent schema creation."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS MediaFiles (
                    relative_path TEXT PRIMARY KEY,
                    sha256_hash TEXT,
                    file_size INTEGER,
                    mtime REAL,
                    last_verified REAL,
                    trust_state TEXT
                )
            """)
            # Create an index on trust_state for fast querying of corrupted files
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_trust_state 
                ON MediaFiles(trust_state)
            """)
            conn.commit()

    def _normalize_path(self, rel_path: Path | str) -> str:
        """
        Forces all paths in the DB to use forward slashes (POSIX style).
        Crucial for cross-platform portability.
        """
        return Path(rel_path).as_posix()

    # --- Core CRUD Operations ---
    
    def upsert_file(self, rel_path: Path | str, file_size: int, mtime: float, 
                    sha256_hash: Optional[str] = None, state: TrustState = TrustState.UNVERIFIED):
        """Inserts a new file or updates an existing one."""
        norm_path = self._normalize_path(rel_path)
        current_time = time.time()
        
        with self._get_connection() as conn:
            conn.execute("""
                INSERT INTO MediaFiles (relative_path, sha256_hash, file_size, mtime, last_verified, trust_state)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(relative_path) DO UPDATE SET
                    sha256_hash = excluded.sha256_hash,
                    file_size = excluded.file_size,
                    mtime = excluded.mtime,
                    last_verified = excluded.last_verified,
                    trust_state = excluded.trust_state
            """, (norm_path, sha256_hash, file_size, mtime, current_time, state.value))
            conn.commit()

    def get_file(self, rel_path: Path | str) -> Optional[Dict[str, Any]]:
        """Retrieves a single file's metadata."""
        norm_path = self._normalize_path(rel_path)
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT * FROM MediaFiles WHERE relative_path = ?", (norm_path,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_state(self, rel_path: Path | str, state: TrustState):
        """Quickly toggle the trust state of a file (e.g., marking it CORRUPTED)."""
        norm_path = self._normalize_path(rel_path)
        with self._get_connection() as conn:
            conn.execute("""
                UPDATE MediaFiles 
                SET trust_state = ?, last_verified = ? 
                WHERE relative_path = ?
            """, (state.value, time.time(), norm_path))
            conn.commit()

    def get_files_by_state(self, state: TrustState) -> List[Dict[str, Any]]:
        """Fetches all files matching a specific state (e.g., find all CORRUPTED)."""
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT * FROM MediaFiles WHERE trust_state = ?", (state.value,))
            return [dict(row) for row in cursor.fetchall()]
            
    def get_all_paths(self) -> set[str]:
        """Returns a set of all relative paths currently tracked in the database."""
        with self._get_connection() as conn:
            cursor = conn.execute("SELECT relative_path FROM MediaFiles")
            return {row['relative_path'] for row in cursor.fetchall()}