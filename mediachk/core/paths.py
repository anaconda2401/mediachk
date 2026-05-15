"""
mediachk.core.paths
===================
Shared filesystem path utilities used by both the CLI and core engine.

Extracted from the old src/main.py so it can be consumed without importing
any CLI or UI dependency (typer, rich, etc.).
"""

from __future__ import annotations

import os
import ctypes
import logging
from pathlib import Path

__all__ = ["get_internal_dir", "get_db_path", "get_parity_dir"]

log = logging.getLogger(__name__)


def get_internal_dir(target_dir: Path) -> Path:
    """
    Creates (if absent) and returns the hidden ``.mediachk`` shadow directory
    inside *target_dir*.

    On Windows the directory is marked as hidden via the Win32 API so it does
    not clutter Explorer's view of the archive folder.

    Args:
        target_dir: The root directory being managed by mediachk.

    Returns:
        The resolved path to ``<target_dir>/.mediachk``.
    """
    internal_dir = target_dir / ".mediachk"
    internal_dir.mkdir(parents=True, exist_ok=True)

    if os.name == "nt":
        FILE_ATTRIBUTE_HIDDEN: int = 0x02
        try:
            ctypes.windll.kernel32.SetFileAttributesW(  # type: ignore[attr-defined]
                str(internal_dir), FILE_ATTRIBUTE_HIDDEN
            )
        except OSError as exc:
            # Non-fatal: shadow dir stays visible in Explorer, but tool works fine.
            log.warning("Could not hide .mediachk directory on Windows: %s", exc)

    return internal_dir


def get_db_path(target_dir: Path) -> Path:
    """
    Returns the canonical path to the mediachk SQLite database.

    The database lives inside the hidden shadow directory so it is never
    accidentally included in a PAR2 protection run or copied alongside media.

    Args:
        target_dir: The root directory being managed by mediachk.

    Returns:
        Path to ``<target_dir>/.mediachk/mediachk.db``.
    """
    return get_internal_dir(target_dir) / "mediachk.db"


def get_parity_dir(target_dir: Path, rel_parent: Path) -> Path:
    """
    Returns the parity output directory for a given relative sub-path,
    preserving the original folder structure inside the shadow directory.

    Example::

        get_parity_dir(Path("/mnt/nas"), Path("movies/2024"))
        # → Path("/mnt/nas/.mediachk/parity/movies/2024")

    Args:
        target_dir: The root directory being managed by mediachk.
        rel_parent: The *parent* component of the file's relative path.

    Returns:
        Resolved path to the matching parity sub-directory (created on demand).
    """
    parity_dir = get_internal_dir(target_dir) / "parity" / rel_parent
    parity_dir.mkdir(parents=True, exist_ok=True)
    return parity_dir
