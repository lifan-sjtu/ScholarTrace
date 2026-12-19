"""本地交互式看板服务：`scholartrace serve`。

使用标准库提供本地调研、配置试跑、运行监控和证据看板。
绑定 127.0.0.1，仅本机访问；run_id 经过白名单校验，避免路径穿越。
"""

from __future__ import annotations

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from ..storage.artifacts import RunStore
from .dashboard import render_dashboard
from .workbench import FILES, Jobs, details, read, recent

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

def _index_page(run_root):
    from html import escape

    options = "".join(f'<option class="card" value="{escape(d.name)}">{escape(d.name)}</option>'
                      for d in recent(run_root))
    template = Path(__file__).with_name("templates") / "workbench.html.j2"
    return template.read_text(encoding="utf8").replace("<!--RUNS-->", options)


def _build_handler(run_root: Path):
    jobs = Jobs(run_root)

    class Handler(BaseHTTPRequestHandler):
        server_version = "ScholarTraceUI/0.1"

        def log_message(self, fmt: str, *args) -> None:  # noqa: A003 - stdlib signature
            pass

        def _send(self, body: str, status: int = 200, ctype: str = "text/html; charset=utf-8") -> None:
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if ctype.startswith(("text/csv", "application/x-ndjson")):
                self.send_header("Content-Disposition", 'attachment; filename="' + self.path.split("/")[-1] + '"')
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, status=200):
            self._send(json.dumps(obj, ensure_ascii=False), status, "application/json; charset=utf-8")

        def do_POST(self):  # noqa: N802
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if (self.path != "/api/start" or self.client_address[0] != "127.0.0.1"
                    or self.headers.get("Origin") != origin or self.headers.get("Host") != origin[7:]
                    or self.headers.get("Content-Type") != "application/json"):
                # A close with unread POST data can reset the socket on Windows.
                # Drain only bounded bodies, without parsing or launching a job.
                length = self.headers.get("Content-Length", "")
                if re.fullmatch(r"[0-9]{1,4}", length) and 0 < int(length) <= 4096:
                    self.connection.settimeout(2)
                    try:
                        self.rfile.read(int(length))
                    except OSError:
                        pass
                return self._json({"error": "请使用本机 127.0.0.1 地址打开工作台"}, 403)
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not 0 < size <= 4096:
                    raise ValueError("请求大小无效")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("参数格式错误")
                key = jobs.launch(data)
            except (KeyError, TypeError, ValueError, OSError) as exc:
                msg = str(exc) if type(exc) is ValueError else "请检查输入范围和项目配置"
                return self._json({"error": msg[:150]}, 400)
            self._json({"run_id": key}, 202)

        def do_GET(self) -> None:  # noqa: N802 - stdlib name
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path in ("/", "/index.html"):
                self._send(_index_page(run_root))
                return
            if path == "/guide":
                guide = Path(__file__).with_name("templates") / "guide.html.j2"
                return self._send(guide.read_text(encoding="utf8"))
            if path == "/api/runs":
                return self._json([{"run_id": d.name, "finished": read(d, "run_manifest.json").get("status") == "completed"}
                                   for d in recent(run_root)])
            if path.startswith(("/api/status/", "/files/")):
                parts = path.split("/")
                key = parts[-1] if path.startswith("/api/status/") else parts[2]
                folder = run_root / key
                if len(parts) != 4 or not _RUN_ID.fullmatch(key) or folder.resolve().parent != run_root.resolve():
                    return self._json({"error": "无效运行编号"}, 400)
                if path.startswith("/api/status/"):
                    if not folder.is_dir() and key != jobs.active and key not in jobs.errors:
                        return self._json({"error": "找不到该记录"}, 404)
                    info = details(folder)
                    return self._json(dict(info, active=jobs.active, error=jobs.errors.get(key)))
                file = folder / parts[3]
                if parts[3] not in FILES or not file.is_file() or file.resolve().parent != folder.resolve():
                    return self._send("文件不可用", 404)
                mime = {".html": "text/html", ".csv": "text/csv", ".jsonl": "application/x-ndjson"}
                return self._send(file.read_text(encoding="utf8"), 200,
                                  mime.get(file.suffix, "application/json") + "; charset=utf-8")
            if path.startswith("/run/"):
                run_id = path[len("/run/"):].strip("/")
                if not _RUN_ID.match(run_id):
                    self._send("非法 run_id", 400, "text/plain; charset=utf-8")
                    return
                run_dir = run_root / run_id
                if run_dir.resolve().parent != run_root.resolve() or not (run_dir / "checkpoint.json").exists():
                    self._send(f"没有这个运行：{run_id}", 404, "text/plain; charset=utf-8")
                    return
                try:
                    html_path = Path(render_dashboard(RunStore(run_root, run_id)))
                    html = html_path.read_text(encoding="utf-8")
                except Exception:  # noqa: BLE001
                    self._send("渲染失败，请检查运行产物", 500, "text/plain; charset=utf-8")
                    return
                self._send(html)
                return
            self._send("Not Found", 404, "text/plain; charset=utf-8")

    return Handler


def make_server(run_root: str | Path = "outputs/runs", host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    """构造 HTTP 服务（不启动），供桌面窗口嵌入或测试使用。"""

    root = Path(run_root)
    return ThreadingHTTPServer((host, port), _build_handler(root))


def serve(run_root: str | Path = "outputs/runs", host: str = "127.0.0.1", port: int = 8787) -> None:
    httpd = make_server(run_root, host, port)
    print(f"[ScholarTrace] 交互式看板：http://{host}:{port}/  （Ctrl+C 停止）")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
