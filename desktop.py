#!/usr/bin/env python3
"""Windowless Windows desktop entry point for PS5 Plugin Navigator.

The local dashboard runs on a background thread. This module only shows a
notification-area icon (no console window); click the icon to reopen the
dashboard or choose "退出" from its menu to stop the local server.
"""

from __future__ import annotations

import ctypes
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
import webbrowser

from app import ROOT, create_server

VERSION = "1.0.2"


def _data_dir() -> Path:
    candidates = []
    for key in ("LOCALAPPDATA", "APPDATA"):
        base = os.environ.get(key)
        if base:
            candidates.append(Path(base) / "PS5PluginNav")
    candidates.append(Path(tempfile.gettempdir()) / "PS5PluginNav")
    for path in candidates:
        try:
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            continue
    return Path(tempfile.gettempdir())


LOG_PATH = _data_dir() / "app.log"
try:
    logging.basicConfig(
        filename=LOG_PATH,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )
except Exception:
    # Logging must never prevent the tray app from starting.
    logging.basicConfig(level=logging.INFO)


def _fatal(message: str) -> None:
    logging.exception(message)
    try:
        ctypes.windll.user32.MessageBoxW(None, message + f"\n\n日志：{LOG_PATH}", "PS5 插件导航", 0x10)
    except Exception:
        pass


def main() -> None:
    logging.info("PS5 Plugin Navigator %s starting (bundled=%s)", VERSION, hasattr(sys, "_MEIPASS"))
    try:
        from PIL import Image
        import pystray

        # pystray uses this optional Vista+ call to opt in to Explorer-restart
        # notifications. Some restricted Windows tokens reject it even though
        # the tray window itself was created. Treat that as non-fatal so the
        # notification-area icon still starts in those environments.
        try:
            from pystray._util import win32 as pystray_win32

            _original_filter_ex = pystray_win32.ChangeWindowMessageFilterEx

            def _safe_message_filter(hwnd, message, action, reserved):
                try:
                    return _original_filter_ex(hwnd, message, action, reserved)
                except OSError:
                    logging.warning("Optional tray message-filter call was rejected; continuing", exc_info=True)
                    return None

            pystray_win32.ChangeWindowMessageFilterEx = _safe_message_filter
        except Exception:
            logging.warning("Could not install tray compatibility shim", exc_info=True)

        server, port = create_server("127.0.0.1", 8765)
        url = f"http://127.0.0.1:{port}/"
        logging.info("Dashboard listening on %s", url)
        threading.Thread(target=server.serve_forever, name="dashboard-http", daemon=True).start()

        image = Image.open(ROOT / "assets" / "icon.png").convert("RGBA")

        def open_dashboard(icon, item=None):
            webbrowser.open(url)

        def exit_app(icon, item=None):
            logging.info("Exit requested from tray")
            icon.stop()

        menu = pystray.Menu(
            pystray.MenuItem("打开 PS5 插件导航", open_dashboard, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", exit_app),
        )
        icon = pystray.Icon("ps5-plugin-nav", image, "PS5 插件导航 — 点击打开", menu)

        def after_visible(icon):
            logging.info("Tray icon visible")
            try:
                threading.Timer(0.45, lambda: webbrowser.open(url)).start()
                icon.notify("已启动，浏览器会自动打开 PS5 插件导航。右键托盘图标可退出。", "PS5 插件导航")
            except Exception:
                logging.warning("Notification failed", exc_info=True)

        icon.run(setup=after_visible)
        server.shutdown()
        server.server_close()
        logging.info("Stopped cleanly")
    except Exception as exc:
        _fatal(f"PS5 插件导航启动失败：{exc}")
        raise


if __name__ == "__main__":
    main()
