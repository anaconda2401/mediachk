import os
import logging
from pathlib import Path
from typing import Set, Optional, Callable
from rich.console import Console

from .database import ArchiveDatabase, TrustState
from .hasher import compute_sha256

DEFAULT_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".mov", ".flv", ".wmv",
    ".jpg", ".jpeg", ".png", ".raw", ".cr2", ".nef",
    ".zip", ".rar", ".7z"
}

console = Console()

class MediaScanner:
    def __init__(self, db: ArchiveDatabase, base_dir: Path | str, extensions: Set[str] = DEFAULT_EXTENSIONS):
        self.db = db
        self.base_dir = Path(base_dir).resolve()
        self.extensions = {ext.lower() for ext in extensions}

    def run_scan(
        self, 
        fast_mode: bool = False, 
        file_progress_cb: Optional[Callable[[str], None]] = None,
        hash_progress_cb: Optional[Callable[[int], None]] = None
    ):
        if not self.base_dir.exists():
            logging.error(f"Target directory does not exist: {self.base_dir}")
            return

        found_relative_paths: Set[str] = set()

        for root, dirs, files in os.walk(self.base_dir):
            # Ignore the shadow directory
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

                if file_progress_cb:
                    file_progress_cb(rel_path)

                self._process_file(file_path, rel_path, fast_mode, hash_progress_cb)

        self._reconcile_missing_files(found_relative_paths)

    def _process_file(
        self, 
        abs_path: Path, 
        rel_path: str, 
        fast_mode: bool, 
        hash_progress_cb: Optional[Callable[[int], None]]
    ):
        try:
            stat = abs_path.stat()
            current_size = stat.st_size
            current_mtime = stat.st_mtime
        except OSError as e:
            logging.error(f"Could not read file stats for {rel_path}: {e}")
            self.db.update_state(rel_path, TrustState.UNVERIFIED)
            return

        db_record = self.db.get_file(rel_path)

        # SCENARIO A: Completely New File
        if not db_record:
            new_hash = compute_sha256(abs_path, progress_callback=hash_progress_cb)
            if new_hash:
                self.db.upsert_file(rel_path, current_size, current_mtime, new_hash, TrustState.VERIFIED)
            else:
                self.db.upsert_file(rel_path, current_size, current_mtime, None, TrustState.UNVERIFIED)
            return

        # SCENARIO B: Intentional Modification Check (1.0s Tolerance)
        size_changed = current_size != db_record["file_size"]
        mtime_diff = abs(current_mtime - db_record["mtime"])
        mtime_changed = mtime_diff > 1.0

        if size_changed or mtime_changed:
            if fast_mode:
                self.db.upsert_file(rel_path, current_size, current_mtime, db_record.get("sha256_hash"), TrustState.MODIFIED)
            else:
                console.print(f"\n[magenta][*] Info: {rel_path} appears modified (Size changed: {size_changed}, Time diff: {mtime_diff:.2f}s). Re-hashing to establish new baseline.[/magenta]")
                new_hash = compute_sha256(abs_path, progress_callback=hash_progress_cb)
                if new_hash:
                    self.db.upsert_file(rel_path, current_size, current_mtime, new_hash, TrustState.VERIFIED)
                else:
                    self.db.update_state(rel_path, TrustState.UNVERIFIED)
            return

        # SCENARIO C: Size and Time match perfectly (Bit Rot Zone)
        if fast_mode:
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
                # Text-only alert to prevent Windows console encoding crashes
                console.print(f"\n[bold red][!] BIT ROT DETECTED: {rel_path} has corrupted![/bold red]")
                self.db.update_state(rel_path, TrustState.CORRUPTED)

    def _reconcile_missing_files(self, found_paths: Set[str]):
        db_paths = set(self.db.get_all_paths())
        missing_paths = db_paths - found_paths
        for missing_path in missing_paths:
            current_record = self.db.get_file(missing_path)
            if current_record and current_record["trust_state"] != TrustState.MISSING.value:
                self.db.update_state(missing_path, TrustState.MISSING)