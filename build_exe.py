#!/usr/bin/env python3
"""Build the standalone windowless Windows tray executable with PyInstaller.

Usage (from the repository root, on Windows):
    python -m pip install -r requirements-build.txt
    python build_exe.py

Output: dist/PS5-Plugin-Nav.exe

The EXE uses the Windows GUI subsystem: no console window appears. Double-click
starts the local server, opens the browser, and places an icon in the system
tray. Use the tray icon to reopen the page or choose "退出" to stop.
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
        "--windowed",
        "--name=PS5-Plugin-Nav",
        f"--icon={ROOT / 'assets' / 'icon.ico'}",
        f"--add-data={ROOT / 'static'}{';'}static",
        f"--add-data={ROOT / 'assets'}{';'}assets",
        "--hidden-import=pystray._win32",
        f"--version-file={ROOT / 'version_info.txt'}",
        str(ROOT / "desktop.py"),
    ]
    print("Running:", " ".join(args))
    subprocess.check_call(args, cwd=str(ROOT))
    exe = ROOT / "dist" / "PS5-Plugin-Nav.exe"
    print(f"Built: {exe} ({exe.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
