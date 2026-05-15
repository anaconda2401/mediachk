"""
mediachk.core.recovery
======================
PAR2-based parity creation and file repair engine.

This module has zero UI dependencies.  All console output is handled by the
CLI layer (mediachk/cli/app.py).  Errors are surfaced via logging and boolean
return values so the caller can decide how to present them.

Hard-fought platform fix
------------------------
All ``subprocess.run()`` calls explicitly pass ``encoding="utf-8"`` to prevent
``UnicodeDecodeError`` on Windows systems where the default console code page
(e.g. CP1252) chokes on UTF-8 output from par2cmdline — particularly any
filenames or log lines that contain non-ASCII characters.
"""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess
from pathlib import Path
from typing import Optional

__all__ = ["RecoveryEngine", "get_par2_executable"]

log = logging.getLogger(__name__)


def get_par2_executable() -> Optional[Path]:
    """
    Locate the par2 binary using a three-step priority chain:

    1. ``<project_root>/bin/par2[.exe]``  — bundled binary (preferred)
    2. ``<project_root>/par2[.exe]``      — legacy root placement
    3. System ``PATH`` (``par2`` or ``par2cmdline``)

    Returns:
        Resolved absolute :class:`~pathlib.Path` to the binary, or ``None``
        if it cannot be found anywhere.
    """
    system = platform.system().lower()
    exec_name = "par2.exe" if system == "windows" else "par2"

    # Resolve relative to *this file*: mediachk/core/recovery.py → ../../bin/
    project_root = Path(__file__).parent.parent.parent
    local_bin = project_root / "bin" / exec_name
    root_bin = project_root / exec_name

    if local_bin.exists():
        return local_bin.resolve()
    if root_bin.exists():
        return root_bin.resolve()

    sys_bin = shutil.which("par2") or shutil.which("par2cmdline")
    return Path(sys_bin) if sys_bin else None


class RecoveryEngine:
    """
    Thin wrapper around the ``par2`` command-line tool.

    Methods return ``True`` on success and ``False`` on any failure so the CLI
    can display appropriate messages without catching exceptions.
    """

    def __init__(self) -> None:
        self.par2_bin: Optional[Path] = get_par2_executable()
        if not self.par2_bin:
            log.warning("PAR2 executable not found. Recovery features are disabled.")

    def is_available(self) -> bool:
        """Return ``True`` if a usable par2 binary was found."""
        return self.par2_bin is not None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def create_parity(
        self,
        target_file: Path,
        parity_dir: Path,
        redundancy_percent: int = 5,
    ) -> bool:
        """
        Generate PAR2 parity files for *target_file* and store them in
        *parity_dir* (the shadow ``.mediachk/parity/…`` tree).

        Uses ``-B<work_dir>`` so par2 resolves the target correctly when the
        parity output lives in a different directory than the source file.

        Args:
            target_file:        Absolute path to the media file to protect.
            parity_dir:         Directory where ``.par2`` files will be written.
            redundancy_percent: Percentage of parity data to generate (default 5).

        Returns:
            ``True`` on success, ``False`` on any error.
        """
        if not self.is_available():
            return False

        target_file = target_file.resolve()
        parity_dir = parity_dir.resolve()
        work_dir = target_file.parent
        parity_output_file = parity_dir / f"{target_file.name}.par2"

        cmd = [
            str(self.par2_bin),
            "c",
            f"-B{work_dir}",
            f"-r{redundancy_percent}",
            str(parity_output_file),
            target_file.name,
        ]

        try:
            result = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",  # Hard-fought Windows fix: prevents CP1252 crash on emoji filenames.
            )
            if result.returncode == 0:
                return True
            log.error(
                "PAR2 create failed for %s (exit %d): %s",
                target_file.name,
                result.returncode,
                result.stderr or result.stdout,
            )
            return False

        except FileNotFoundError:
            log.error("PAR2 binary not found at runtime: %s", self.par2_bin)
            return False
        except (subprocess.SubprocessError, OSError) as exc:
            log.error("Failed to execute PAR2 create for %s: %s", target_file.name, exc)
            return False

    def repair_file(self, target_file: Path, parity_dir: Path) -> bool:
        """
        Attempt to repair *target_file* using its PAR2 parity data.

        On success, par2 leaves a ``<filename>.1`` backup of the original
        corrupted file.  This method cleans that up automatically.

        Args:
            target_file: Absolute path to the corrupted media file.
            parity_dir:  Directory containing the ``.par2`` index file.

        Returns:
            ``True`` if the file was successfully repaired, ``False`` otherwise.
        """
        if not self.is_available():
            return False

        target_file = target_file.resolve()
        parity_dir = parity_dir.resolve()
        work_dir = target_file.parent
        par2_index = parity_dir / f"{target_file.name}.par2"

        if not par2_index.exists():
            log.error(
                "No parity data found for %s in shadow directory. Cannot repair.",
                target_file.name,
            )
            return False

        cmd = [
            str(self.par2_bin),
            "r",
            f"-B{work_dir}",
            str(par2_index),
        ]

        try:
            result = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                encoding="utf-8",  # Hard-fought Windows fix: prevents CP1252 crash on emoji filenames.
            )
            if result.returncode == 0:
                self._cleanup_par2_backup(work_dir / f"{target_file.name}.1")
                return True

            log.error(
                "PAR2 repair failed for %s (exit %d): %s",
                target_file.name,
                result.returncode,
                result.stderr or result.stdout,
            )
            return False

        except FileNotFoundError:
            log.error("PAR2 binary not found at runtime: %s", self.par2_bin)
            return False
        except (subprocess.SubprocessError, OSError) as exc:
            log.error("Failed to execute PAR2 repair for %s: %s", target_file.name, exc)
            return False

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _cleanup_par2_backup(self, backup_file: Path) -> None:
        """
        Remove the ``<filename>.1`` backup that par2 leaves after a successful
        repair.  Failure is non-fatal — the repair itself succeeded.
        """
        try:
            if backup_file.exists():
                backup_file.unlink()
        except OSError as exc:
            log.warning(
                "Repaired successfully, but could not remove backup %s: %s",
                backup_file.name,
                exc,
            )
