#!/usr/bin/env python3
"""PS5 插件导航 — scan a PS5 on the LAN and list its web admin pages.

Only the Python standard library is used. The HTTP server listens on loopback
by default; the actual TCP/HTTP probes go directly from this computer to the
PS5 IP entered in the page.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import html
import ipaddress
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
STATIC = ROOT / "static"
DEFAULT_PORT = 8765
MAX_PORT = 65535
SCAN_TIMEOUT = 0.22
SCAN_CONCURRENCY = 1200
HTTP_TIMEOUT = 1.6
MAX_HTTP_BYTES = 2_000_000
CACHE_VERSION = 1


def data_directory() -> Path:
    """Return the per-user folder for local app data, with safe fallbacks."""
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


CACHE_DIR = data_directory()
LAST_SCAN_FILE = CACHE_DIR / "last_scan.json"


def save_last_scan(result: dict) -> bool:
    """Atomically save the latest successful scan on this computer."""
    tmp_name = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="last_scan.", suffix=".tmp", dir=str(CACHE_DIR))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"version": CACHE_VERSION, "result": result}, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, LAST_SCAN_FILE)
        return True
    except (OSError, TypeError, ValueError):
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        return False


def load_last_scan() -> dict | None:
    """Return the last saved scan if it is present and structurally valid."""
    try:
        with LAST_SCAN_FILE.open("r", encoding="utf-8") as f:
            cached = json.load(f)
        if not isinstance(cached, dict) or cached.get("version") != CACHE_VERSION:
            return None
        result = cached.get("result")
        if not isinstance(result, dict) or result.get("ok") is not True:
            return None
        if not isinstance(result.get("ip"), str) or not isinstance(result.get("web"), list):
            return None
        if not isinstance(result.get("other_open_ports"), list):
            return None
        for key in ("scanned_ports", "web_count", "elapsed_ms", "open_port_count",
                    "start_port", "end_port"):
            if not isinstance(result.get(key), int) or isinstance(result.get(key), bool):
                return None
        if not isinstance(result.get("finished_at"), str) or not result["finished_at"]:
            return None
        return result
    except (OSError, ValueError, TypeError):
        return None

# Friendly names for PS5 homebrew web services commonly seen in the wild.
# Matching is by port *and* a title keyword, so a different service that
# happens to use the same port is still shown under its own title.
KNOWN_SERVICES = {
    8084: {
        "name": "Payload Manager",
        "desc": "安装、管理和更新 PS5 payload",
        "icon": "🧩",
        "tag": "插件管理",
        "match": ("payload manager",),
        "order": 1,
    },
    8888: {
        "name": "Web 文件管理器",
        "desc": "浏览、上传、下载 PS5 上的文件",
        "icon": "📁",
        "tag": "文件管理",
        "match": ("file manager",),
        "order": 2,
    },
    10101: {
        "name": "ShadowMount+ Library",
        "desc": "游戏库、安装与存储管理",
        "icon": "💿",
        "tag": "游戏库",
        "match": ("shadowmount",),
        "order": 3,
    },
    9999: {
        "name": "CheatRunner",
        "desc": "金手指与作弊码管理",
        "icon": "🎯",
        "tag": "游戏工具",
        "match": ("cheatrunner",),
        "order": 4,
    },
    10271: {
        "name": "ViceHUD Native",
        "desc": "GTA VI 字幕与 HUD 增强设置",
        "icon": "📺",
        "tag": "游戏工具",
        "match": ("vicehud",),
        "order": 5,
    },
    7788: {
        "name": "Payload · 游戏时长",
        "desc": "查看游戏时长统计（Play time）",
        "icon": "⏱️",
        "tag": "统计",
        "match": ("payload",),
        "order": 6,
    },
}

def validate_target(ip: str, start: int, end: int) -> tuple[str, int, int]:
    """Validate the user supplied PS5 address and port interval."""
    try:
        addr = str(ipaddress.IPv4Address(str(ip).strip()))
    except Exception:
        raise ValueError("请输入有效的 IPv4 地址")
    if not (1 <= start <= end <= MAX_PORT):
        raise ValueError("端口范围无效：起始端口必须 ≤ 结束端口，且在 1–65535 之间")
    return addr, start, end


async def _check_port(
    host: str, port: int, timeout: float, sem: asyncio.Semaphore
) -> int | None:
    async with sem:
        conn = None
        try:
            conn = asyncio.open_connection(host, port)
            reader, writer = await asyncio.wait_for(conn, timeout=timeout)
        except (asyncio.TimeoutError, OSError):
            return None
        except Exception:
            return None
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass
        return port


async def scan_tcp(
    host: str,
    start: int,
    end: int,
    timeout: float = SCAN_TIMEOUT,
    concurrency: int = SCAN_CONCURRENCY,
) -> list[int]:
    """Connect to every port in the range with bounded concurrency."""
    sem = asyncio.Semaphore(concurrency)
    opened: list[int] = []
    batch_size = 2400
    for low in range(start, end + 1, batch_size):
        high = min(end, low + batch_size - 1)
        tasks = [
            asyncio.create_task(_check_port(host, p, timeout, sem))
            for p in range(low, high + 1)
        ]
        for fut in asyncio.as_completed(tasks):
            port = await fut
            if port is not None:
                opened.append(port)
    return sorted(opened)


def _decode_body(raw: bytes, headers) -> str:
    encoding = (headers.get("Content-Encoding") or "").lower()
    if "gzip" in encoding:
        try:
            raw = gzip.decompress(raw)
        except Exception:
            try:
                raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
            except Exception:
                pass
    elif "deflate" in encoding:
        try:
            raw = zlib.decompress(raw)
        except Exception:
            pass
    charset = headers.get_content_charset() or "utf-8"
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def probe_http(host: str, port: int) -> dict | None:
    """Try one HTTP GET and return basic page info if this looks like a web UI."""
    url = f"http://{host}:{port}/"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 PS5-Plugin-Nav/1.0",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Encoding": "gzip, identity",
        },
    )
    status = 0
    headers = None
    raw = b""
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            status = getattr(resp, "status", 200)
            headers = resp.headers
            raw = resp.read(MAX_HTTP_BYTES)
    except urllib.error.HTTPError as exc:
        # Some panels answer 401/403/404 and still serve a useful HTML shell.
        status = exc.code
        headers = exc.headers
        try:
            raw = exc.read(MAX_HTTP_BYTES)
        except Exception:
            raw = b""
    except Exception:
        return None
    if headers is None:
        return None
    text = _decode_body(raw, headers)
    content_type = (headers.get("Content-Type") or "").lower()
    match = re.search(r"<title[^>]*>([\s\S]*?)</title>", text, flags=re.I)
    title = re.sub(r"\s+", " ", html.unescape(match.group(1))).strip() if match else ""
    looks_html = ("html" in content_type) or bool(re.search(r"<html|<body|<title", text, flags=re.I))
    if not title and not looks_html:
        return None
    return {
        "port": port,
        "url": url,
        "status": status,
        "title": title,
        "content_type": content_type,
        "_text": text[:12000],
    }


def classify_web(page: dict, host: str) -> dict:
    """Attach a friendly name/description to an HTTP page from the PS5."""
    port = page["port"]
    title = page.get("title") or ""
    info = KNOWN_SERVICES.get(port)
    recognized = False
    if info and any(k in title.lower() for k in info["match"]):
        recognized = True
    if recognized:
        name = info["name"]
        desc = info["desc"]
        icon = info["icon"]
        tag = info["tag"]
        order = info["order"]
    else:
        name = title or "HTTP 服务"
        desc = f"端口 {port} 上运行的网页服务"
        icon = "🌐"
        tag = "未识别"
        order = 100
    # Pull a short version-looking token out of the page title, if present.
    version = ""
    vm = re.search(r"\bv\d+(?:\.\d+)+", title, flags=re.I)
    if vm:
        version = vm.group(0)
    return {
        "port": port,
        "url": f"http://{host}:{port}/",
        "title": title,
        "name": name,
        "description": desc,
        "icon": icon,
        "tag": tag,
        "version": version,
        "recognized": recognized,
        "order": order,
    }


def scan_ps5(ip: str, start: int, end: int) -> dict:
    host, start, end = validate_target(ip, start, end)
    started = time.perf_counter()
    open_ports = asyncio.run(scan_tcp(host, start, end))
    pages: list[dict] = []
    if open_ports:
        workers = min(24, len(open_ports))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for result in pool.map(lambda p: probe_http(host, p), open_ports):
                if result is not None:
                    pages.append(result)
    web = []
    http_ports = set()
    for raw_page in pages:
        raw_page.pop("_text", None)
        http_ports.add(raw_page["port"])
        web.append(classify_web(raw_page, host))
    web.sort(key=lambda p: (p["order"], p["port"]))
    other = [p for p in open_ports if p not in http_ports]
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    return {
        "ok": True,
        "ip": host,
        "start_port": start,
        "end_port": end,
        "scanned_ports": end - start + 1,
        "open_port_count": len(open_ports),
        "web_count": len(web),
        "elapsed_ms": elapsed_ms,
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "web": web,
        "other_open_ports": other,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "PS5PluginNav/1.0"

    def log_message(self, fmt, *args):
        # Keep the console quiet unless started with an explicit debug env.
        return

    def _send(self, status: int, body: bytes, content_type: str):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, status: int, obj: dict):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        route = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "application/javascript; charset=utf-8"),
            "/favicon.svg": ("favicon.svg", "image/svg+xml; charset=utf-8"),
        }.get(path)
        if route:
            name, ctype = route
            try:
                data = (STATIC / name).read_bytes()
            except OSError:
                self._json(500, {"ok": False, "error": "静态文件缺失"})
                return
            self._send(200, data, ctype)
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "service": "ps5-plugin-nav", "version": "1.0.3"})
            return
        if path == "/api/last-scan":
            self._json(200, {"ok": True, "result": load_last_scan()})
            return
        self._json(404, {"ok": False, "error": "没有这个页面"})

    def do_POST(self):
        path = urllib.parse.urlsplit(self.path).path
        if path != "/api/scan":
            self._json(404, {"ok": False, "error": "没有这个接口"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 8192:
                raise ValueError("请求大小无效")
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            ip = str(data.get("ip", ""))
            start = int(data.get("start", 1))
            end = int(data.get("end", MAX_PORT))
            result = scan_ps5(ip, start, end)
            save_last_scan(result)
            self._json(200, result)
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
        except Exception as exc:  # keep the browser error readable; details go to console
            print(f"[scan error] {exc!r}", file=sys.stderr, flush=True)
            self._json(500, {"ok": False, "error": f"扫描失败：{exc}"})


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second process bind the same address and
    # port as an already-running instance, making requests go to either copy.
    # Keep the default strict binding there so create_server really picks the
    # next free port when an older PS5 Plugin Navigator is still running.
    allow_reuse_address = os.name != "nt"


def create_server(host: str, preferred_port: int):
    """Bind the first free localhost port in a small range and return it."""
    server = None
    port = preferred_port
    for candidate in range(preferred_port, preferred_port + 20):
        try:
            server = ReusableThreadingHTTPServer((host, candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit(f"无法启动服务：端口 {preferred_port}–{preferred_port + 19} 都被占用")
    return server, port


def run_server(host: str, preferred_port: int, open_browser: bool) -> None:
    server, port = create_server(host, preferred_port)
    url = f"http://127.0.0.1:{port}/"
    print("┌──────────────────────────────────────────────┐")
    print("│  PS5 插件导航 已启动                          │")
    print("└──────────────────────────────────────────────┘")
    print(f"  浏览器打开： {url}", flush=True)
    print("  保持这个窗口开着；按 Ctrl+C 停止。", flush=True)
    print(flush=True)
    if open_browser:
        threading.Timer(0.45, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="PS5 插件导航：扫描 PS5 上运行的插件网页后台")
    parser.add_argument("--host", default="127.0.0.1", help="本地网页监听地址（默认仅本机 127.0.0.1）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="本地网页端口（默认 8765）")
    parser.add_argument("--no-open", action="store_true", help="不要自动打开浏览器")
    args = parser.parse_args()
    run_server(args.host, args.port, not args.no_open)


if __name__ == "__main__":
    main()
