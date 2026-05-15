"""
mediachk.cli.app
================
Typer-based CLI entry point.

This module is the **only** place in the codebase that imports ``rich`` or
``typer``.  All core engine logic lives in ``mediachk.core`` and
``mediachk.data`` and receives UI callbacks — never direct console handles.

Hard-fought fixes preserved here
---------------------------------
1. ``fast: int = typer.Option(0, "--fast", is_flag=True, ...)``
   Using ``int`` instead of ``bool`` disables Typer's buggy bool-flag
   auto-generator (Typer/Click <0.13 issue).  The value is converted back to
   ``bool`` before being passed to the engine.

2. All subprocess calls in the engine layer pass ``encoding="utf-8"`` to
   prevent ``UnicodeDecodeError`` on Windows when filenames contain emoji or
   non-ASCII characters.
"""

import typer
from pathlib import Path
from typing import Optional



from rich.console import Console
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from mediachk.core.paths import get_db_path, get_internal_dir, get_parity_dir
from mediachk.core.scanner import MediaScanner
from mediachk.core.recovery import RecoveryEngine
from mediachk.data.database import ArchiveDatabase, TrustState

# ---------------------------------------------------------------------------
# Typer app + shared console
# ---------------------------------------------------------------------------

app = typer.Typer(
    name="mediachk",
    help="Media Integrity Archive Manager — local-first bit-rot detection.",
    add_completion=False,
)
console = Console()


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@app.command()
def scan(
    target_dir: Path = typer.Argument(..., help="The directory or drive to scan."),
    # 🐛 TROJAN HORSE FIX: Using 'int' instead of 'bool' completely disables
    # Typer's buggy bool-flag auto-generator (Typer/Click <0.13).
    # flag_value=1 ensures --fast returns 1 (not None) when present.
    # --fast → 1, omitted → 0.  Converted to bool before reaching the engine.
    fast: int = typer.Option(
        0,
        "--fast",
        is_flag=True,
        flag_value=1,
        help="Fast mode: trust OS metadata, skip re-hashing. Default is Deep (full SHA-256).",
    ),

) -> None:
    """Scan a directory for new, modified, or bit-rotted media files."""
    target_dir = target_dir.resolve()

    if not target_dir.exists() or not target_dir.is_dir():
        console.print(f"[bold red]Error:[/bold red] Directory '{target_dir}' does not exist.")
        raise typer.Exit(code=1)

    db_path = get_db_path(target_dir)
    console.print(f"[bold blue]Initializing Archive Database at:[/bold blue] {db_path}")

    db = ArchiveDatabase(db_path)
    scanner = MediaScanner(db, target_dir)

    # Convert the int trick back to a proper bool for the engine.
    fast_mode: bool = bool(fast)

    mode_text = (
        "[yellow]FAST SCAN (Skipping hashes on metadata-matching files)[/yellow]"
        if fast_mode
        else "[magenta]DEEP SCAN (Hashing all files to check for bit rot)[/magenta]"
    )
    console.print(f"[*] Engine Mode: {mode_text}")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        DownloadColumn(),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    ) as progress:
        scan_task = progress.add_task("[cyan]Scanning filesystem...", total=None)
        hash_task = progress.add_task("[magenta]Hashing data...", total=None)

        def update_file_ui(rel_path: str) -> None:
            progress.update(scan_task, description=f"[cyan]Checking: {rel_path[-40:]}")

        def update_hash_ui(bytes_read: int) -> None:
            progress.advance(hash_task, advance=bytes_read)

        def engine_log_cb(level: str, message: str) -> None:
            """Bridge engine events to rich console output."""
            if level == "error":
                console.print(f"\n[bold red]{message}[/bold red]")
            elif level == "warning":
                console.print(f"\n[yellow]{message}[/yellow]")
            else:
                console.print(f"\n[magenta]{message}[/magenta]")

        scanner.run_scan(
            fast_mode=fast_mode,
            file_progress_cb=update_file_ui,
            hash_progress_cb=update_hash_ui,
            log_cb=engine_log_cb,
        )

    console.print("\n[bold green][v] Scan Complete![/bold green]")
    # Show the status summary inline after every scan.
    status(target_dir)


@app.command()
def status(
    target_dir: Path = typer.Argument(..., help="The directory or drive to check."),
) -> None:
    """Display the current integrity report for a scanned directory."""
    target_dir = target_dir.resolve()
    db_path = get_db_path(target_dir)

    if not db_path.exists():
        console.print(
            f"[bold yellow]No archive database found in '{target_dir}'. "
            "Run 'scan' first.[/bold yellow]"
        )
        raise typer.Exit(code=1)

    db = ArchiveDatabase(db_path)

    verified = db.get_files_by_state(TrustState.VERIFIED)
    modified = db.get_files_by_state(TrustState.MODIFIED)
    corrupted = db.get_files_by_state(TrustState.CORRUPTED)
    missing = db.get_files_by_state(TrustState.MISSING)

    table = Table(
        title=f"Archive Integrity Report: {target_dir.name}",
        show_header=True,
        header_style="bold white",
    )
    table.add_column("State", style="dim")
    table.add_column("Count", justify="right")
    table.add_column("Status", justify="center")

    table.add_row("VERIFIED", str(len(verified)), "[green]HEALTHY[/green]")
    table.add_row(
        "MODIFIED",
        str(len(modified)),
        "[yellow]NEEDS REVIEW[/yellow]" if modified else "-",
    )
    table.add_row(
        "MISSING",
        str(len(missing)),
        "[red]OFFLINE/DELETED[/red]" if missing else "-",
    )
    table.add_row(
        "CORRUPTED",
        str(len(corrupted)),
        "[bold red]BIT ROT DETECTED[/bold red]" if corrupted else "-",
    )

    console.print(table)

    if corrupted:
        console.print("\n[bold red][!] CORRUPTED FILES (Immediate Action Required):[/bold red]")
        for f in corrupted:
            console.print(f"  - {f['relative_path']}")

    if missing:
        console.print("\n[yellow][i] MISSING FILES (Check if accidentally deleted/moved):[/yellow]")
        for f in missing[:5]:
            console.print(f"  - {f['relative_path']}")
        if len(missing) > 5:
            console.print(f"  ... and {len(missing) - 5} more.")


@app.command()
def protect(
    target_dir: Path = typer.Argument(..., help="Directory to protect with PAR2 parity."),
    level: int = typer.Option(5, "--level", help="Redundancy percentage (default 5%)."),
) -> None:
    """Generate PAR2 parity data for all VERIFIED files in a directory."""
    target_dir = target_dir.resolve()
    db_path = get_db_path(target_dir)

    if not db_path.exists():
        console.print("[bold red]Database not found. Run 'scan' first.[/bold red]")
        raise typer.Exit(1)

    db = ArchiveDatabase(db_path)
    engine = RecoveryEngine()

    if not engine.is_available():
        console.print(
            "[bold red]Error: PAR2 engine not found. Did you run setup.py?[/bold red]"
        )
        raise typer.Exit(1)

    healthy_files = db.get_files_by_state(TrustState.VERIFIED)
    if not healthy_files:
        console.print("[yellow]No VERIFIED files found to protect.[/yellow]")
        return

    console.print(
        f"[bold blue]Generating {level}% parity data for {len(healthy_files)} files...[/bold blue]"
    )

    success_count = 0
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        task = progress.add_task("Protecting files...", total=len(healthy_files))

        for record in healthy_files:
            abs_path = target_dir / record["relative_path"]
            rel_parent = Path(record["relative_path"]).parent
            parity_dir = get_parity_dir(target_dir, rel_parent)

            progress.update(task, description=f"Protecting: {abs_path.name}", advance=1)

            if not (parity_dir / f"{abs_path.name}.par2").exists():
                if engine.create_parity(abs_path, parity_dir, redundancy_percent=level):
                    success_count += 1

    console.print(f"[bold green][v] Protected {success_count} new files.[/bold green]")


@app.command()
def repair(
    target_dir: Path = typer.Argument(..., help="Directory containing corrupted files."),
) -> None:
    """Attempt to repair CORRUPTED files using their PAR2 parity data."""
    target_dir = target_dir.resolve()
    db_path = get_db_path(target_dir)
    db = ArchiveDatabase(db_path)
    engine = RecoveryEngine()

    corrupted_files = db.get_files_by_state(TrustState.CORRUPTED)

    if not corrupted_files:
        console.print(
            "[bold green]No corrupted files found in the database. You are safe![/bold green]"
        )
        return

    console.print(
        f"[bold red]Found {len(corrupted_files)} corrupted file(s). Attempting repair...[/bold red]"
    )

    for record in corrupted_files:
        abs_path = target_dir / record["relative_path"]
        rel_parent = Path(record["relative_path"]).parent
        parity_dir = get_internal_dir(target_dir) / "parity" / rel_parent

        console.print(f"[*] Trying to repair: {record['relative_path']}")

        if engine.repair_file(abs_path, parity_dir):
            console.print("  [bold green][v] Repair successful![/bold green]")
            db.update_state(record["relative_path"], TrustState.UNVERIFIED)
        else:
            console.print(
                "  [bold red]X  Repair failed (missing parity data or corruption too severe).[/bold red]"
            )

    console.print(
        "[bold cyan]Repair run complete. Run a deep scan to update the database state.[/bold cyan]"
    )


# ---------------------------------------------------------------------------
# Direct execution guard
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    app()
