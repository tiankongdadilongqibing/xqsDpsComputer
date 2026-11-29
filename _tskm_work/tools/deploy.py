#!/usr/bin/env python3
"""
Safe plugin deployment script for TskAnalyzer (modeled after DpsMeter _dpsm_work/deploy.py).
Checks that twinkle_starknightsX.exe is not running, backs up previous DLL, copies freshly built
TskAnalyzer.dll into BepInEx/plugins/TskAnalyzer/, and verifies SHA-256 before/after.
Strictly ASCII stdout for GBK console safety.
"""

import argparse
import datetime
import hashlib
import os
import shutil
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
WORK_DIR = os.path.dirname(SCRIPT_DIR)
GAME_ROOT = os.path.dirname(WORK_DIR)
BUILT_DLL = os.path.join(WORK_DIR, "src", "bin", "Release", "TskAnalyzer.dll")
TARGET_DIR = os.path.join(GAME_ROOT, "BepInEx", "plugins", "TskAnalyzer")
TARGET_DLL = os.path.join(TARGET_DIR, "TskAnalyzer.dll")
BACKUP_ROOT = os.path.join(WORK_DIR, "deploy-backup")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def is_game_running() -> bool:
    p = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq twinkle_starknightsX.exe"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return "twinkle_starknightsX.exe" in (p.stdout or "")


def main() -> int:
    ap = argparse.ArgumentParser(description="Safely deploy TskAnalyzer.dll into BepInEx/plugins/TskAnalyzer")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--tag", default="deploy")
    args = ap.parse_args()

    if is_game_running():
        print("[ERR] twinkle_starknightsX.exe is running! Close the game before replacing DLL.")
        return 2

    if not os.path.exists(BUILT_DLL):
        print(f"[ERR] built DLL not found: {BUILT_DLL}. Run dotnet build first.")
        return 1

    new_hash = sha256(BUILT_DLL)
    old_hash = sha256(TARGET_DLL) if os.path.exists(TARGET_DLL) else "NONE"
    print(f"[DEPLOY] built={new_hash[:12]} current={old_hash[:12]} dry_run={args.dry_run}")

    if args.dry_run:
        return 0

    os.makedirs(TARGET_DIR, exist_ok=True)
    if os.path.exists(TARGET_DLL):
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        bdir = os.path.join(BACKUP_ROOT, f"pre-{args.tag}-{ts}-{old_hash[:8]}")
        os.makedirs(bdir, exist_ok=True)
        shutil.copy2(TARGET_DLL, os.path.join(bdir, "TskAnalyzer.dll"))
        print(f"[BACKUP] saved previous DLL to {bdir}")

    shutil.copy2(BUILT_DLL, TARGET_DLL)
    verify_hash = sha256(TARGET_DLL)
    if verify_hash != new_hash:
        print(f"[ERR] SHA256 mismatch after copy: {verify_hash} != {new_hash}")
        return 3

    print(f"[OK] deployed {TARGET_DLL} sha256={verify_hash[:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
