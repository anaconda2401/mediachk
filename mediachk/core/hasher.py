"""
mediachk.core.hasher
====================
Memory-efficient SHA-256 computation for large media files.

Reads files in fixed-size chunks to avoid loading multi-GB files into RAM.
An optional progress callback decouples byte-counting from any specific UI
framework (rich, tqdm, etc.).
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Callable, Optional

__all__ = ["compute_sha256"]

log = logging.getLogger(__name__)

# 64 KB per chunk — small enough to avoid RAM exhaustion on 100 GB+ media files,
# large enough to keep system-call overhead negligible.
_DEFAULT_CHUNK_SIZE: int = 65_536


def compute_sha256(
    file_path: Path | str,
    chunk_size: int = _DEFAULT_CHUNK_SIZE,
    progress_callback: Optional[Callable[[int], None]] = None,
) -> Optional[str]:
    """
    Compute the SHA-256 hex digest of *file_path* in a streaming fashion.

    Args:
        file_path:         Absolute path to the file to hash.
        chunk_size:        Number of bytes to read per iteration.
        progress_callback: Called after each chunk with the number of bytes
                           just read.  Pass a rich ``progress.advance`` shim or
                           any callable — this module has no UI dependency.

    Returns:
        The lowercase hex-digest string (64 characters), or ``None`` if the
        file could not be read (permission denied, I/O error, etc.).
    """
    path = Path(file_path)
    hasher = hashlib.sha256()

    try:
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)
                if progress_callback is not None:
                    progress_callback(len(chunk))

        return hasher.hexdigest()

    except PermissionError:
        log.error("Permission denied while hashing: %s", path.name)
        return None
    except OSError as exc:
        log.error("OS error reading %s: %s", path.name, exc)
        return None
