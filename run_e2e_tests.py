import os
import sys
import shutil
import random
import subprocess
from pathlib import Path
from rich.console import Console

console = Console()
TEST_DIR = Path("./e2e_sandbox")
DUMMY_FILE = TEST_DIR / "test_video.mp4"

def run_cli(*args: str) -> str:
    """Runs the mediachk CLI and returns the combined stdout+stderr output."""
    cmd = [sys.executable, "mediachk.py"] + list(args)
    # Force the child process to use UTF-8 throughout. Without this, rich's
    # DownloadColumn emits Windows-1252 characters (e.g. 0x97 middle-dot) that
    # cannot be decoded by the UTF-8 reader on the parent side.
    # NOTE: Do NOT set TERM=dumb — it breaks Typer's is_flag argument parsing.
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["COLUMNS"] = "120"         # stable width — prevents rich auto-detection
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",          # never crash on any stray byte
        env=env,
    )
    return (result.stdout or "") + (result.stderr or "")



def setup_sandbox():
    """Creates a clean test directory with a dummy file."""
    if TEST_DIR.exists():
        shutil.rmtree(TEST_DIR)
    TEST_DIR.mkdir()
    
    with open(DUMMY_FILE, "wb") as f:
        f.write(os.urandom(1024 * 1024))
        
    console.print(f"[dim]Created sandbox at {TEST_DIR} with dummy media.[/dim]")

def simulate_bit_rot():
    """Flips a single bit in the file and perfectly restores the timestamp."""
    stat = DUMMY_FILE.stat()
    original_atime = stat.st_atime
    original_mtime = stat.st_mtime

    data = bytearray(DUMMY_FILE.read_bytes())
    
    pos = len(data) // 2
    data[pos] ^= (1 << random.randint(0, 7))
    
    DUMMY_FILE.write_bytes(data)
    os.utime(DUMMY_FILE, (original_atime, original_mtime))
    console.print(f"[dim]Injected silent bit rot into {DUMMY_FILE.name} (timestamps preserved).[/dim]")

def cleanup():
    """Removes the test sandbox."""
    if TEST_DIR.exists():
        shutil.rmtree(TEST_DIR)
    console.print("[dim]Sandbox cleaned up.[/dim]")

def main():
    console.print("\n[bold cyan][ START ] MediaChk End-to-End Test Suite[/bold cyan]")
    setup_sandbox()

    output = ""
    fast_output = ""
    deep_output = ""

    try:
        console.print("\n[bold yellow]Test 1: Initializing & Deep Scan[/bold yellow]")
        output = run_cli("scan", str(TEST_DIR))
        assert "Scan Complete!" in output, "Scan failed to complete."
        assert "HEALTHY" in output, "File was not marked as healthy."
        
        db_path = TEST_DIR / ".mediachk" / "mediachk.db"
        assert db_path.exists(), "Shadow directory database was not created!"
        console.print("[green][PASS] Deep scan successfully verified the new file and created DB.[/green]")

        console.print("\n[bold yellow]Test 2: Generating PAR2 Protection[/bold yellow]")
        output = run_cli("protect", str(TEST_DIR))
        assert "Protected 1 new files" in output, "Protection engine failed to report success."
        
        parity_file = TEST_DIR / ".mediachk" / "parity" / "test_video.mp4.par2"
        assert parity_file.exists(), "Parity shadow file was not created!"
        console.print("[green][PASS] Parity files successfully generated in the shadow directory.[/green]")

        console.print("\n[bold yellow]Test 3: Fast Scan (Unchanged Data)[/bold yellow]")
        output = run_cli("scan", str(TEST_DIR), "--fast")
        assert "HEALTHY" in output, "Fast scan falsely flagged unchanged data."
        console.print("[green][PASS] Fast scan correctly trusted unchanged OS metadata.[/green]")

        console.print("\n[bold yellow]Test 4: Simulating Hardware Bit Rot & Detection[/bold yellow]")
        simulate_bit_rot()
        
        fast_output = run_cli("scan", str(TEST_DIR), "--fast")
        assert "BIT ROT DETECTED" not in fast_output, "Fast scan improperly hashed the file."
        
        deep_output = run_cli("scan", str(TEST_DIR))
        assert "BIT ROT DETECTED" in deep_output, "Deep scan FAILED to catch silent bit rot!"
        console.print("[green][PASS] Deep scan successfully pierced the timestamp disguise and caught the corruption.[/green]")

        console.print("\n[bold yellow]Test 5: Recovery Engine Repair[/bold yellow]")
        output = run_cli("repair", str(TEST_DIR))
        assert "Repair successful" in output, "Recovery engine failed to repair the file."
        
        backup_file = TEST_DIR / "test_video.mp4.1"
        assert not backup_file.exists(), "Recovery engine failed to delete the .1 backup file!"
        console.print("[green][PASS] File perfectly repaired using shadow parity data and cleaned up.[/green]")

        console.print("\n[bold yellow]Test 6: Post-Repair Integrity Check[/bold yellow]")
        output = run_cli("scan", str(TEST_DIR))
        assert "HEALTHY" in output, "Repaired file failed the follow-up Deep Scan hash check!"
        console.print("[green][PASS] Repaired file hash completely matches the original database baseline.[/green]")

    except AssertionError as e:
        console.print(f"\n[bold red][FAIL] TEST FAILED:[/bold red] {e}")
        console.print("[bold red]Dumping CLI Output for debugging:[/bold red]\n")
        
        if "Fast scan improperly" in str(e):
            console.print(fast_output, markup=False)
        elif "FAILED to catch silent bit rot" in str(e):
            console.print(deep_output, markup=False)
        else:
            console.print(output, markup=False)
        return

    finally:
        cleanup()


    console.print("\n[bold green][OK] ALL SYSTEMS GO. Architecture is rock solid![/bold green]\n")

if __name__ == "__main__":
    main()