#!/usr/bin/env python3
"""Build the standalone Windows console executable with PyInstaller.

Usage (from the repository root, on Windows):
    python -m pip install -r requirements-build.txt
    python build_exe.py

Output: dist/PS5-Plugin-Nav.exe

The EXE uses the console subsystem on purpose: double-clicking opens a small
window that shows the local dashboard URL and keeps running until closed
(Ctrl+C or the window's X button stops the local server).
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main() -> None:
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name=PS5-Plugin-Nav",
        f"--icon={ROOT / 'assets' / 'icon.ico'}",
        f"--add-data={ROOT / 'static'}{';'}static",
        f"--version-file={ROOT / 'version_info.txt'}",
        str(ROOT / "app.py"),
    ]
    print("Running:", " ".join(args))
    subprocess.check_call(args, cwd=str(ROOT))
    exe = ROOT / "dist" / "PS5-Plugin-Nav.exe"
    print(f"Built: {exe} ({exe.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
