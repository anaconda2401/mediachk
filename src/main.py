import os
import typer
from pathlib import Path
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, DownloadColumn, TimeElapsedColumn
from rich.table import Table

from .database import ArchiveDatabase, TrustState
from .scanner import MediaScanner
from .recovery import RecoveryEngine

app = typer.Typer(
    name="mediachk",
    help="Media Integrity Archive Manager - Local-first bit rot detection.",
    add_completion=False
)
console = Console()

def get_internal_dir(target_dir: Path) -> Path:
    """Creates and returns the hidden .mediachk directory."""
    internal_dir = target_dir / ".mediachk"
    internal_dir.mkdir(parents=True, exist_ok=True)
    
    # Hide the directory on Windows so it doesn't clutter the UI
    if os.name == 'nt':
        import ctypes
        FILE_ATTRIBUTE_HIDDEN = 0x02
        try:
            ctypes.windll.kernel32.SetFileAttributesW(str(internal_dir), FILE_ATTRIBUTE_HIDDEN)
        except Exception:
            pass 
            
    return internal_dir

def get_db_path(target_dir: Path) -> Path:
    """Routes the database into the hidden shadow directory."""
    return get_internal_dir(target_dir) / "mediachk.db"

@app.command()
def scan(
    target_dir: Path = typer.Argument(..., help="The directory or drive to scan"),
    # 🐛 THE TROJAN HORSE FIX: By using 'int' instead of 'bool', we completely 
    # disable Typer's buggy auto-generator. If --fast is used, it returns 1. Otherwise 0.
    fast: int = typer.Option(0, "--fast", is_flag=True, help="Fast: Trust OS metadata. Default is Deep."),
):
    target_dir = target_dir.resolve()
    if not target_dir.exists() or not target_dir.is_dir():
        console.print(f"[bold red]Error:[/bold red] Directory '{target_dir}' does not exist.")
        raise typer.Exit(code=1)

    db_path = get_db_path(target_dir)
    console.print(f"[bold blue]Initializing Archive Database at:[/bold blue] {db_path}")
    
    db = ArchiveDatabase(db_path)
    scanner = MediaScanner(db, target_dir)

    # 🐛 We seamlessly convert the 1 or 0 back into a True/False for the engine!
    fast_mode = bool(fast)
    
    mode_text = "[yellow]FAST SCAN (Skipping Hashes on matching files)[/yellow]" if fast_mode else "[magenta]DEEP SCAN (Hashing all files to check for Bit Rot)[/magenta]"
    console.print(f"[*] Engine Mode: {mode_text}")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        DownloadColumn(),
        TimeElapsedColumn(),
        console=console,
        transient=True 
    ) as progress:
        
        scan_task = progress.add_task("[cyan]Scanning filesystem...", total=None)
        hash_task = progress.add_task("[magenta]Hashing data...", total=None)

        def update_file_ui(rel_path: str):
            progress.update(scan_task, description=f"[cyan]Checking: {rel_path[-40:]}")
            
        def update_hash_ui(bytes_read: int):
            progress.advance(hash_task, advance=bytes_read)

        scanner.run_scan(
            fast_mode=fast_mode, 
            file_progress_cb=update_file_ui, 
            hash_progress_cb=update_hash_ui
        )

    console.print("\n[bold green][v] Scan Complete![/bold green]")
    status(target_dir)


@app.command()
def status(target_dir: Path = typer.Argument(..., help="The directory or drive to check")):
    target_dir = target_dir.resolve()
    db_path = get_db_path(target_dir)
    
    if not db_path.exists():
        console.print(f"[bold yellow]No archive database found in '{target_dir}'. Run a scan first.[/bold yellow]")
        raise typer.Exit(code=1)

    db = ArchiveDatabase(db_path)
    
    verified = db.get_files_by_state(TrustState.VERIFIED)
    modified = db.get_files_by_state(TrustState.MODIFIED)
    corrupted = db.get_files_by_state(TrustState.CORRUPTED)
    missing = db.get_files_by_state(TrustState.MISSING)

    table = Table(title=f"Archive Integrity Report: {target_dir.name}", show_header=True, header_style="bold white")
    table.add_column("State", style="dim")
    table.add_column("Count", justify="right")
    table.add_column("Status", justify="center")

    table.add_row("VERIFIED", str(len(verified)), "[green]HEALTHY[/green]")
    table.add_row("MODIFIED", str(len(modified)), "[yellow]NEEDS REVIEW[/yellow]" if modified else "-")
    table.add_row("MISSING", str(len(missing)), "[red]OFFLINE/DELETED[/red]" if missing else "-")
    table.add_row("CORRUPTED", str(len(corrupted)), "[bold red]BIT ROT DETECTED[/bold red]" if corrupted else "-")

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
    target_dir: Path = typer.Argument(..., help="Directory to protect"),
    level: int = typer.Option(5, "--level", help="Redundancy percentage (default 5%)")
):
    target_dir = target_dir.resolve()
    db_path = get_db_path(target_dir)
    
    if not db_path.exists():
        console.print("[bold red]Database not found. Run 'scan' first.[/bold red]")
        raise typer.Exit(1)

    db = ArchiveDatabase(db_path)
    engine = RecoveryEngine()
    
    if not engine.is_available():
        console.print("[bold red]Error: PAR2 engine not found. Did you run setup.py?[/bold red]")
        raise typer.Exit(1)

    healthy_files = db.get_files_by_state(TrustState.VERIFIED)
    if not healthy_files:
        console.print("[yellow]No VERIFIED files found to protect.[/yellow]")
        return

    console.print(f"[bold blue]Generating {level}% Parity Data for {len(healthy_files)} files...[/bold blue]")
    
    success_count = 0
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console) as progress:
        task = progress.add_task("Protecting files...", total=len(healthy_files))
        
        for record in healthy_files:
            abs_path = target_dir / record['relative_path']
            rel_parent = Path(record['relative_path']).parent
            
            # Route parity files into .mediachk/parity/ preserving structure
            parity_dir = get_internal_dir(target_dir) / "parity" / rel_parent
            parity_dir.mkdir(parents=True, exist_ok=True)
            
            progress.update(task, description=f"Protecting: {abs_path.name}", advance=1)
            
            if not (parity_dir / f"{abs_path.name}.par2").exists():
                if engine.create_parity(abs_path, parity_dir, redundancy_percent=level):
                    success_count += 1

    console.print(f"[bold green][v] Protected {success_count} new files.[/bold green]")


@app.command()
def repair(target_dir: Path = typer.Argument(..., help="Directory containing corrupted files")):
    target_dir = target_dir.resolve()
    db_path = get_db_path(target_dir)
    db = ArchiveDatabase(db_path)
    engine = RecoveryEngine()

    corrupted_files = db.get_files_by_state(TrustState.CORRUPTED)
    
    if not corrupted_files:
        console.print("[bold green]No corrupted files found in the database. You are safe![/bold green]")
        return

    console.print(f"[bold red]Found {len(corrupted_files)} corrupted files. Attempting repair...[/bold red]")
    
    for record in corrupted_files:
        abs_path = target_dir / record['relative_path']
        rel_parent = Path(record['relative_path']).parent
        
        # Tell the engine to look in the shadow directory
        parity_dir = get_internal_dir(target_dir) / "parity" / rel_parent
        
        console.print(f"[*] Trying to repair: {record['relative_path']}")
        
        if engine.repair_file(abs_path, parity_dir):
            console.print(f"  [bold green][v] Repair successful![/bold green]")
            db.update_state(record['relative_path'], TrustState.UNVERIFIED)
        else:
            console.print(f"  [bold red]X Repair failed (Missing parity or corruption too severe)[/bold red]")
    
    console.print("[bold cyan]Repair run complete. Run a deep scan to update the database state.[/bold cyan]")

if __name__ == "__main__":
    app()