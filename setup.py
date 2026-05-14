import os
import sys
import platform
import subprocess
import shutil
import urllib.request
import json
import zipfile
import hashlib
import time
import importlib.util
import logging
from pathlib import Path
import io

# --- Configuration ---
REQUIRED_PACKAGES = {
    "typer": "0.12.3",
    "rich": "13.7.1",
    "watchdog": "4.0.1"
}
GITHUB_REPO = "animetosho/par2cmdline-turbo"
API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
BIN_DIR = Path("./bin").resolve()
LOG_FILE = Path("setup.log")

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)]
)

def check_package(pkg):
    return importlib.util.find_spec(pkg) is not None

def install_packages():
    logging.info("Checking Python dependencies...")
    for pkg, version in REQUIRED_PACKAGES.items():
        if check_package(pkg):
            logging.info(f"  [✓] {pkg} is present.")
        else:
            logging.warning(f"  [!] {pkg} missing. Installing version {version}...")
            try:
                subprocess.check_call([sys.executable, "-m", "pip", "install", f"{pkg}=={version}"], timeout=60)
            except Exception as e:
                logging.error(f"  [X] Failed to install {pkg}: {e}")

def fetch_url(url, retries=3, timeout=15):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'MediaChk-Bootstrap'})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read()
        except Exception as e:
            if attempt < retries - 1:
                logging.warning(f"  [!] Network hiccup, retrying ({attempt+1}/{retries})...")
                time.sleep(2 ** attempt)
            else:
                logging.error(f"  [X] Network failure: {e}")
                return None

def safe_extract(zip_bytes, extract_path):
    """Secure extraction with Zip Slip protection."""
    extract_path = Path(extract_path).resolve()
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for member in z.infolist():
            # Path Traversal Protection: Resolve target relative to extract_path
            target_path = (extract_path / member.filename).resolve()
            if not str(target_path).startswith(str(extract_path)):
                raise PermissionError(f"Security Alert: Path traversal blocked: {member.filename}")
            
            # Extract individual member
            z.extract(member, extract_path)

def verify_checksum(bin_data, asset_name, checksum_raw):
    """Verify download against the release's SHA256 manifest."""
    if not checksum_raw:
        return False
    
    actual_hash = hashlib.sha256(bin_data).hexdigest()
    lines = checksum_raw.decode().splitlines()
    
    for line in lines:
        if asset_name in line and actual_hash in line:
            return True
    return False

def setup_par2():
    logging.info("Searching for par2cmdline...")
    
    if shutil.which("par2") or shutil.which("par2cmdline"):
        logging.info("  [✓] par2 found in system PATH.")
        return

    # API Discovery
    release_raw = fetch_url(API_URL)
    if not release_raw: return
    release_data = json.loads(release_raw.decode())
    
    system, machine = platform.system().lower(), platform.machine().lower()
    target_asset = None
    checksum_asset = None
    
    # Matching logic for binary and checksum file
    keywords = ["win", "x64", ".zip"] if system == "windows" else ["linux", "amd64", ".zip"]
    for asset in release_data.get("assets", []):
        name = asset["name"].lower()
        if all(k in name for k in keywords): target_asset = asset
        if "sha256" in name: checksum_asset = asset

    if not target_asset:
        logging.error("  [X] No compatible binary in this release.")
        return

    # 1. Download Binary & Checksum
    bin_content = fetch_url(target_asset["browser_download_url"])
    if not bin_content: return
    
    # 2. Checksum Validation (The 'Integrity' Core)
    if checksum_asset:
        logging.info("  [*] Verifying download integrity...")
        checksum_raw = fetch_url(checksum_asset["browser_download_url"])
        if verify_checksum(bin_content, target_asset["name"], checksum_raw):
            logging.info("  [✓] SHA256 Match: Download is authentic.")
        else:
            logging.error("  [X] CHECKSUM MISMATCH! Potential corruption or MITM attack.")
            return

    # 3. Atomic Write & Secure Extract
    BIN_DIR.mkdir(exist_ok=True)
    try:
        logging.info(f"  [*] Extracting {target_asset['name']}...")
        safe_extract(bin_content, BIN_DIR)
        
        # 4. Robust Discovery
        exec_name = "par2.exe" if system == "windows" else "par2"
        found = list(BIN_DIR.rglob(exec_name))
        if found:
            final_bin = found[0]
            if system != "windows": os.chmod(final_bin, 0o755)
            logging.info(f"  [✓] Binary ready: {final_bin}")
        else:
            logging.error("  [X] Extraction succeeded, but binary missing from expected paths.")
    except Exception as e:
        logging.error(f"  [X] Setup failed: {e}")

def main():
    print("=== Media Integrity Archive Manager: Environment Setup ===\n")
    install_packages()
    print("")
    setup_par2()
    logging.info("\nBootstrap complete. Check setup.log for full trace.")

if __name__ == "__main__":
    main()