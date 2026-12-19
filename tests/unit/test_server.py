"""交互式看板服务测试：运行列表、单 run 页面、路径穿越拦截。"""

from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from scholartrace.reporting.server import _build_handler
from scholartrace.reporting.workbench import Jobs


@pytest.fixture()
def run_root(tmp_path: Path) -> Path:
    for run_id, _evidence in (("run-a", 2), ("run-b", 0)):
        run_dir = tmp_path / run_id
        run_dir.mkdir(parents=True)
        state = {
            "run_id": run_id,
            "stage": "done",
            "representative_papers": [],
            "candidate_citations": [],
            "documents": [],
            "evidence": [],
            "verifications": [],
            "gaps": [],
            "claims": [],
            "decisions": [],
            "finished": run_id == "run-a",
            "stop_reason": "finished" if run_id == "run-a" else "no_progress",
        }
        (run_dir / "checkpoint.json").write_text(
            json.dumps({"state": state, "budget": {"steps": 3}}), encoding="utf-8"
        )
    return tmp_path


@pytest.fixture()
def base_url(run_root: Path):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _build_handler(run_root))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_index_lists_runs(base_url: str) -> None:
    page = httpx.get(base_url + "/", timeout=10).text
    assert "run-a" in page and "run-b" in page
    assert page.count('class="card"') == 2


def test_run_page_renders_dashboard(base_url: str) -> None:
    response = httpx.get(base_url + "/run/run-a", timeout=20)
    assert response.status_code == 200
    assert "证据" in response.text
    assert "搜索" in response.text or "筛选" in response.text


def test_unknown_run_returns_404(base_url: str) -> None:
    response = httpx.get(base_url + "/run/nope", timeout=10)
    assert response.status_code == 404


def test_traversal_rejected(base_url: str) -> None:
    response = httpx.get(base_url + "/run/%2e%2e%2fconfigs", timeout=10)
    assert response.status_code == 400


def test_local_launch_and_files(base_url, monkeypatch):
    data = {"mode": "dry"}
    monkeypatch.setattr(Jobs, "launch", lambda self, data: "trial")
    with httpx.Client(base_url=base_url, trust_env=False) as client:
        assert client.post("/api/start", json=data).status_code == 403
        assert client.post("/api/start", json=data, headers={"Origin": "https://example.org"}).status_code == 403
        assert client.post("/api/start", json=data, headers={"Origin": base_url}).status_code == 202
        assert client.get("/files/run-a/checkpoint.json").status_code == 404
        assert client.get("/api/status/%2e%2e").status_code == 400
        assert client.get("/guide").status_code == 200
        assert client.get("/api/status/run-a").json()["dashboard"]
