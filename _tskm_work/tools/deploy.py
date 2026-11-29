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
BUILT_DIR = os.path.join(WORK_DIR, "src", "bin", "Release")
BUILT_DLLS = ["TskAnalyzer.dll", "TskAnalyzer.Core.dll"]
TARGET_DIR = os.path.join(GAME_ROOT, "BepInEx", "plugins", "TskAnalyzer")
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

    missing = [os.path.join(BUILT_DIR, f) for f in BUILT_DLLS if not os.path.exists(os.path.join(BUILT_DIR, f))]
    if missing:
        print(f"[ERR] built DLL(s) not found: {missing}. Run dotnet build first.")
        return 1

    new_hashes = {f: sha256(os.path.join(BUILT_DIR, f)) for f in BUILT_DLLS}
    old_hashes = {
        f: (sha256(os.path.join(TARGET_DIR, f)) if os.path.exists(os.path.join(TARGET_DIR, f)) else "NONE")
        for f in BUILT_DLLS
    }
    for f in BUILT_DLLS:
        print(f"[DEPLOY] {f} built={new_hashes[f][:12]} current={old_hashes[f][:12]} dry_run={args.dry_run}")

    if args.dry_run:
        return 0

    os.makedirs(TARGET_DIR, exist_ok=True)
    existing = [f for f in BUILT_DLLS if os.path.exists(os.path.join(TARGET_DIR, f))]
    if existing:
        ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        bdir = os.path.join(BACKUP_ROOT, f"pre-{args.tag}-{ts}-{old_hashes['TskAnalyzer.dll'][:8]}")
        os.makedirs(bdir, exist_ok=True)
        for f in existing:
            shutil.copy2(os.path.join(TARGET_DIR, f), os.path.join(bdir, f))
        print(f"[BACKUP] saved previous DLL(s) to {bdir}")

    for f in BUILT_DLLS:
        src_p = os.path.join(BUILT_DIR, f)
        dst_p = os.path.join(TARGET_DIR, f)
        shutil.copy2(src_p, dst_p)
        verify_hash = sha256(dst_p)
        if verify_hash != new_hashes[f]:
            print(f"[ERR] SHA256 mismatch after copy for {f}: {verify_hash} != {new_hashes[f]}")
            return 3
        print(f"[OK] deployed {dst_p} sha256={verify_hash[:16]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
