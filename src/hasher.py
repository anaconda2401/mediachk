import hashlib
import logging
from pathlib import Path
from typing import Optional, Callable

def compute_sha256(
    file_path: Path | str, 
    chunk_size: int = 65536, # 64KB chunks prevent RAM exhaustion on massive media files
    progress_callback: Optional[Callable[[int], None]] = None
) -> Optional[str]:
    """
    Computes the SHA256 hash of a file in a memory-efficient way.
    
    Args:
        file_path: The absolute path to the file.
        chunk_size: Bytes to read per iteration.
        progress_callback: A function that takes the number of bytes read (used for UI).
        
    Returns:
        The hex digest string of the SHA256 hash, or None if the file couldn't be read.
    """
    file_path = Path(file_path)
    hasher = hashlib.sha256()

    try:
        with open(file_path, "rb") as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)
                
                # Report back to the UI progress bar (if one was provided)
                if progress_callback:
                    progress_callback(len(chunk))
                    
        return hasher.hexdigest()
        
    except PermissionError:
        logging.error(f"Permission denied while trying to hash: {file_path.name}")
        return None
    except OSError as e:
        logging.error(f"OS error reading {file_path.name}: {e}")
        return None