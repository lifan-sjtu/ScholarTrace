"""本地交互式看板服务：`scholartrace serve`。

零外部依赖：stdlib ``http.server`` 提供一个运行列表页和每个 run 的证据看板。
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

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_INDEX_STYLE = """
body{font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;margin:0;background:#0f1115;color:#e6e6e6}
.wrap{max-width:1100px;margin:0 auto;padding:32px 20px}
h1{font-size:22px;margin:0 0 6px}
.meta{color:#9aa4b2;font-size:13px;margin-bottom:22px}
input{width:100%;box-sizing:border-box;padding:10px 12px;border-radius:8px;border:1px solid #2a2f3a;
  background:#171a21;color:#e6e6e6;font-size:14px;margin-bottom:18px}
.card{display:block;text-decoration:none;color:inherit;background:#171a21;border:1px solid #262b36;
  border-radius:10px;padding:14px 16px;margin-bottom:12px}
.card:hover{border-color:#4c7dff}
.card h2{font-size:15px;margin:0 0 6px}
.row{display:flex;gap:18px;flex-wrap:wrap;color:#9aa4b2;font-size:12px}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;background:#232a36;font-size:11px;margin-left:8px}
.tag.ok{background:#123524;color:#5fd38d}.tag.bad{background:#3a1d1d;color:#ff8a8a}
.quick{display:flex;flex-wrap:wrap;gap:12px;align-items:center;background:#171a21;border:1px solid #262b36;
  border-radius:10px;padding:12px 14px;margin-bottom:16px}
.quick label{font-size:12px;color:#9aa4b2;margin-right:6px}
.quick select{background:#0f1115;color:#e6e6e6;border:1px solid #2a2f3a;border-radius:7px;padding:6px 8px}
.quick button{background:#245c8f;color:#fff;border:0;border-radius:7px;padding:7px 14px;cursor:pointer}
"""

_INDEX_JS = """
const input=document.getElementById('q');
input.addEventListener('input',()=>{const v=input.value.toLowerCase();
 document.querySelectorAll('.card').forEach(c=>{c.style.display=c.dataset.k.includes(v)?'':'none';});});
"""


def _fmt_int(value: object) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "–"


def _summarise_run(run_dir: Path) -> dict:
    info: dict = {"run_id": run_dir.name, "finished": None, "stage": "", "stop_reason": "",
                  "documents": None, "evidence": None, "candidates": None,
                  "papers": None, "mtime": run_dir.stat().st_mtime}
    manifest_path = run_dir / "run_manifest.json"
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            info.update(
                finished=manifest.get("status") == "completed",
                stop_reason=str(manifest.get("stop_reason") or "")[:160],
            )
        except (OSError, ValueError):
            pass
    checkpoint = run_dir / "checkpoint.json"
    if checkpoint.exists():
        try:
            payload = json.loads(checkpoint.read_text(encoding="utf-8"))
            state = payload.get("state") or {}
            budget = payload.get("budget") or {}
            info.update(
                finished=state.get("finished") if info["finished"] is None else info["finished"],
                stage=state.get("stage", ""),
                stop_reason=(state.get("stop_reason") or info["stop_reason"] or "")[:160],
                documents=len(state.get("documents") or []),
                evidence=len(state.get("evidence") or []),
                candidates=len(state.get("candidate_citations") or []),
                papers=len(state.get("representative_papers") or []),
                steps=budget.get("steps"),
            )
        except (OSError, ValueError):
            pass
    return info


def _index_page(run_root: Path) -> str:
    runs = sorted((p for p in run_root.iterdir() if p.is_dir() and (p / "checkpoint.json").exists()),
                  key=lambda p: p.stat().st_mtime, reverse=True) if run_root.exists() else []
    cards = []
    for run_dir in runs:
        info = _summarise_run(run_dir)
        state = "未完成" if info["finished"] is None else ("已完成" if info["finished"] else "已停止")
        cls = "ok" if info["finished"] else "bad"
        reason = info["stop_reason"] or "运行中或尚无停止原因"
        key = f'{info["run_id"]} {reason} {info["stage"]}'.lower()
        cards.append(
            f'<a class="card" data-k="{_escape(key)}" href="/run/{info["run_id"]}">'
            f'<h2>{_escape(info["run_id"])}<span class="tag {cls}">{state}</span></h2>'
            f'<div class="row"><span>阶段 {_escape(str(info["stage"] or "–"))}</span>'
            f'<span>代表作 {_fmt_int(info["papers"])}</span>'
            f'<span>候选引用 {_fmt_int(info["candidates"])}</span>'
            f'<span>全文 {_fmt_int(info["documents"])}</span>'
            f'<span>证据 {_fmt_int(info["evidence"])}</span>'
            f'<span>步数 {_fmt_int(info.get("steps"))}</span></div>'
            f'<div class="row" style="margin-top:6px"><span>{_escape(reason)}</span></div></a>'
        )
    body = "".join(cards) or '<p class="meta">还没有运行产物。先执行 scripts\\run_agent.bat。</p>'
    options = "".join(f'<option value="{_escape(r.name)}">{_escape(r.name)}</option>' for r in runs)
    aspects = [
        ("overview", "概览"), ("papers", "代表作"), ("citations", "候选引用"), ("documents", "全文"),
        ("evidence", "正文证据"), ("stats", "分类统计"), ("scholars", "身份核验"), ("gaps", "缺口与失败"),
        ("decisions", "决策过程"), ("llm", "模型调用"), ("claims", "结论"),
    ]
    aspect_options = "".join(f'<option value="{k}">{n}</option>' for k, n in aspects)
    quick = (
        f'<div class="quick"><label>运行 <select id="run">{options}</select></label>'
        f'<label>想看什么 <select id="aspect">{aspect_options}</select></label>'
        f'<button id="open">打开</button></div>'
        if runs
        else ""
    )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>ScholarTrace 运行</title><style>{_INDEX_STYLE}</style></head><body><div class="wrap">
<h1>ScholarTrace 运行列表</h1>
<div class="meta">共 {len(runs)} 次运行 · 选择运行和想看的方面，或直接点击卡片进入</div>
{quick}
<input id="q" placeholder="搜索 run_id / 停止原因 / 阶段">
{body}
</div><script>{_INDEX_JS}
const open=document.getElementById('open');
if(open)open.addEventListener('click',()=>{{const r=document.getElementById('run').value,
  a=document.getElementById('aspect').value;location.href='/run/'+encodeURIComponent(r)+'#'+a;}});
</script></body></html>"""


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _build_handler(run_root: Path):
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
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802 - stdlib name
            parsed = urlparse(self.path)
            path = unquote(parsed.path)
            if path in ("/", "/index.html"):
                self._send(_index_page(run_root))
                return
            if path == "/api/runs":
                dirs = sorted(
                    (p for p in run_root.iterdir() if p.is_dir() and (p / "checkpoint.json").exists()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                ) if run_root.exists() else []
                self._send(
                    json.dumps(
                        [{"run_id": d.name, "finished": _summarise_run(d).get("finished")} for d in dirs],
                        ensure_ascii=False,
                    ),
                    200,
                    "application/json; charset=utf-8",
                )
                return
            if path.startswith("/run/"):
                run_id = path[len("/run/"):].strip("/")
                if not _RUN_ID.match(run_id):
                    self._send("非法 run_id", 400, "text/plain; charset=utf-8")
                    return
                run_dir = run_root / run_id
                if not (run_dir / "checkpoint.json").exists():
                    self._send(f"没有这个运行：{run_id}", 404, "text/plain; charset=utf-8")
                    return
                try:
                    html_path = Path(render_dashboard(RunStore(run_root, run_id)))
                    html = html_path.read_text(encoding="utf-8")
                except Exception as exc:  # noqa: BLE001 - 展示给使用者
                    import traceback
                    self._send(f"渲染失败：{exc}\n{traceback.format_exc()}", 500, "text/plain; charset=utf-8")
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
