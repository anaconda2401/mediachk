import subprocess
import logging
import platform
from pathlib import Path
from typing import Optional

def get_par2_executable() -> Optional[Path]:
    """Locates the par2 binary."""
    system = platform.system().lower()
    exec_name = "par2.exe" if system == "windows" else "par2"
    
    local_bin = Path(__file__).parent.parent / "bin" / exec_name
    root_bin = Path(__file__).parent.parent / exec_name

    if local_bin.exists():
        return local_bin.resolve()
    if root_bin.exists():
        return root_bin.resolve()
        
    import shutil
    sys_bin = shutil.which("par2") or shutil.which("par2cmdline")
    return Path(sys_bin) if sys_bin else None

class RecoveryEngine:
    def __init__(self):
        self.par2_bin = get_par2_executable()
        if not self.par2_bin:
            logging.warning("PAR2 executable not found. Recovery features disabled.")

    def is_available(self) -> bool:
        return self.par2_bin is not None

    def create_parity(self, target_file: Path, parity_dir: Path, redundancy_percent: int = 5) -> bool:
        if not self.is_available(): return False
        
        target_file = target_file.resolve()
        parity_dir = parity_dir.resolve()
        work_dir = target_file.parent
        
        parity_output_file = parity_dir / f"{target_file.name}.par2"
        
        # Uses -B to correctly link the parity file in the shadow directory to the real target file
        cmd = [
            str(self.par2_bin),
            "c",
            f"-B{str(work_dir)}",
            f"-r{redundancy_percent}",
            str(parity_output_file),
            target_file.name
        ]
        
        try:
            result = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True)
            if result.returncode == 0:
                return True
            else:
                logging.error(f"PAR2 Create Failed for {target_file.name}: {result.stderr or result.stdout}")
                return False
        except Exception as e:
            logging.error(f"Failed to execute PAR2: {e}")
            return False

    def repair_file(self, target_file: Path, parity_dir: Path) -> bool:
        if not self.is_available(): return False
        
        target_file = target_file.resolve()
        parity_dir = parity_dir.resolve()
        work_dir = target_file.parent
        
        par2_index = parity_dir / f"{target_file.name}.par2"
        
        if not par2_index.exists():
            logging.error(f"No parity data found for {target_file.name} in shadow directory. Cannot repair.")
            return False

        cmd = [
            str(self.par2_bin),
            "r",
            f"-B{str(work_dir)}",
            str(par2_index)
        ]
        
        try:
            result = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True)
            if result.returncode == 0:
                # Clean up the .1 backup file left behind by par2
                backup_file = work_dir / f"{target_file.name}.1"
                try:
                    if backup_file.exists():
                        backup_file.unlink()
                except Exception as e:
                    logging.warning(f"Repaired successfully, but could not delete backup {backup_file.name}: {e}")
                
                return True
            else:
                logging.error(f"PAR2 Repair Failed for {target_file.name}. Error: {result.stderr or result.stdout}")
                return False
        except Exception as e:
            logging.error(f"Failed to execute PAR2: {e}")
            return False