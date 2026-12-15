"""LoggingLLM 原始响应缓存测试。"""

from __future__ import annotations

from scholartrace.llm.logged import LoggingLLM
from scholartrace.storage.artifacts import RunStore


class _Inner:
    supports_generation = True
    model = "test-model"

    def __init__(self) -> None:
        self.calls = 0

    def complete_json(self, *, system: str, user: str) -> dict[str, object]:
        self.calls += 1
        return {"citation_types": ["background"], "sentiment": "neutral", "reason": "ok"}


def test_llm_cache_reuses_identical_request(tmp_path) -> None:
    store = RunStore(tmp_path, "run-cache")
    inner = _Inner()
    llm = LoggingLLM(inner, store)
    first = llm.complete_json(system="s", user="u")
    second = llm.complete_json(system="s", user="u")
    assert first == second
    assert inner.calls == 1
    lines = [line for line in (store.run_dir / "llm_responses.jsonl").read_text(encoding="utf-8").splitlines() if line]
    assert '"cache_hit": true' in lines[-1]
