# MediaChk

**MediaChk** is a local-first, CLI-driven archival integrity manager. It is designed to detect silent data corruption (bit rot) in your media archives using chunked SHA-256 hashing, and orchestrates parity-based recovery using `par2cmdline`.

## Features

- **Bit Rot Detection**: Deep scans read your media files in memory-efficient chunks to establish and verify SHA-256 baselines.
- **Fast Metadata Scans**: `fast` mode trusts OS-level metadata (size and modification time) to quickly verify unchanged files without re-hashing multi-gigabyte media.
- **Parity Protection & Repair**: Automatically generates PAR2 parity data for healthy files and seamlessly repairs corrupted files when bit rot is detected.
- **Intelligent State Machine**: Tracks files through a precise lifecycle: `UNVERIFIED` → `VERIFIED` → `MODIFIED` → `CORRUPTED` / `MISSING`.
- **Zero Clutter**: Stores all checksum databases and parity files in a hidden `.mediachk/` shadow directory, keeping your media folders clean.
- **Cross-Platform**: Built for Windows, macOS, and Linux, with special attention paid to handling legacy Windows console encoding issues.

---

## Installation

MediaChk requires **Python 3.10+**.

1. **Clone the repository**:
   ```bash
   git clone https://github.com/anaconda2401/mediachk.git
   cd mediachk
   ```

2. **Bootstrap the Environment**:
   Run the setup script to automatically download and verify the correct `par2cmdline` binary for your operating system (with built-in SHA256 integrity checks and Zip Slip protection):
   ```bash
   python setup.py
   ```

3. **Install the Package**:
   Install MediaChk and its dependencies in editable mode:
   ```bash
   pip install -e .
   ```

---

## Usage

You can run MediaChk via the `mediachk` command (if installed via pip) or `python mediachk.py`.

### 1. Scan your archive

To establish a baseline or check for bit rot, run a deep scan on your directory:
```bash
mediachk scan ./videos
```

If you only want to quickly check for newly added or intentionally modified files (trusting OS metadata for existing files), use the `--fast` flag:
```bash
mediachk scan ./videos --fast
```

### 2. Check Integrity Status

View a summary of your archive's health, including a breakdown of verified, modified, missing, and corrupted files:
```bash
mediachk status ./videos
```

### 3. Protect your media

Generate PAR2 parity data for all currently `VERIFIED` files. This parity data is stored in the hidden `.mediachk` directory. You can specify a redundancy percentage (default is 5%):
```bash
mediachk protect ./videos --level 5
```

### 4. Repair Corrupted Files

If a deep scan detects `CORRUPTED` files (bit rot), use the repair command to restore them using the previously generated parity data:
```bash
mediachk repair ./videos
```
*Note: Run `scan` again after a successful repair to update the database state back to `VERIFIED`.*

---

## Trust States

The core of MediaChk is an SQLite-backed state machine that tracks the integrity of every file:

- `UNVERIFIED`: Newly discovered file. Size and modification time are recorded, but a deep SHA-256 hash is pending.
- `VERIFIED`: The file's SHA-256 hash perfectly matches the stored database baseline.
- `MODIFIED`: The file's size or timestamp changed (intentional edit). A deep scan is required to establish a new baseline.
- `CORRUPTED`: The file's size and timestamp match the database, but the SHA-256 hash differs. **Silent bit rot detected.**
- `MISSING`: The file is no longer present on disk (deleted or drive offline).

---

## Architecture

MediaChk follows strict SOLID principles, completely decoupling the UI from the core scanning engine:

- **`mediachk/cli/`**: The presentation layer. Uses `typer` for routing and `rich` for beautiful console output and progress bars.
- **`mediachk/core/`**: The pure business logic. Handles filesystem scanning, chunked SHA-256 hashing, and the PAR2 recovery engine. No UI dependencies exist here; events are emitted via callbacks.
- **`mediachk/data/`**: The SQLite data access layer. Uses POSIX-style paths internally to guarantee cross-platform database portability.

---

## Development & Testing

MediaChk includes a comprehensive test suite.

**Run Unit Tests:**
Validates core logic, hasher invariants, database CRUD, and the scanner state machine.
```bash
pytest tests/ -v
```

**Run End-to-End Integration Tests:**
Creates a dummy filesystem, injects actual byte-level bit rot while preserving timestamps, and verifies that the CLI successfully detects and repairs the corruption.
```bash
python run_e2e_tests.py
```
