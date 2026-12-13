"""ScholarTrace 桌面窗口：本地服务 + 原生窗口（pywebview）。

用法：
    python scripts/desktop_ui.py [端口]

关闭窗口后自动停止本地服务。
"""

from __future__ import annotations

import socket
import sys
import threading
from pathlib import Path

import webview

from scholartrace.reporting.server import make_server


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else free_port()
    httpd = make_server("outputs/runs", "127.0.0.1", port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        webview.create_window(
            "ScholarTrace 证据看板",
            f"http://127.0.0.1:{port}/",
            width=1280,
            height=860,
            min_size=(900, 600),
        )
        webview.start()
    finally:
        httpd.shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
