"""模型调用日志：每个请求/响应写入 llm_responses.jsonl，便于过程审计。

包装而非改客户端：任何 LLMClient 实现（OpenAI 兼容端点、离线脚本）都能被记录，
测试里也可以注入不落盘的 store。
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from ..storage.artifacts import RunStore
from .base import LLMClient


def _json_default(value: Any) -> Any:
    """请求里偶尔混有 pydantic 对象：按字段序列化，保证缓存键稳定且不抛错。"""

    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return str(value)


class LoggingLLM:
    def __init__(self, inner: LLMClient, store: RunStore | None = None, *, cache: bool = True) -> None:
        self.inner = inner
        self.tool_budget = None
        self.store = store
        self.cache_enabled = cache and getattr(inner, "supports_generation", False)
        self.cache_path = store.run_dir / "llm_cache.json" if store is not None else None
        self.cache: dict[str, Any] = {}
        if self.cache_enabled and self.cache_path and self.cache_path.exists():
            try:
                self.cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.cache = {}

    @property
    def supports_generation(self) -> bool:
        return bool(getattr(self.inner, "supports_generation", True))

    def decide(self, context: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
        return self._call(
            "decide",
            {"context": context, "actions": actions},
            lambda: self.inner.decide(context, actions),
        )

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        return self._call(
            "complete_json",
            {"system": system, "user": user},
            lambda: self.inner.complete_json(system=system, user=user),
        )

    def complete_text(self, *, system: str, user: str) -> str:
        return self._call(
            "complete_text",
            {"system": system, "user": user},
            lambda: self.inner.complete_text(system=system, user=user),
        )

    def _cache_key(self, kind: str, request: dict[str, Any]) -> str:
        payload = {
            "kind": kind,
            "model": getattr(self.inner, "model", ""),
            "request": request,
        }
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default)
        return hashlib.sha256(text.encode()).hexdigest()

    def _call(self, kind: str, request: dict[str, Any], run: Any) -> Any:
        started = time.monotonic()
        record: dict[str, Any] = {"kind": kind, "request": request}
        # 规则规划器也经过这里以便留痕；标明它不是模型调用，避免成本统计混淆。
        if not getattr(self.inner, "supports_generation", True):
            record["local_policy"] = True
        key = self._cache_key(kind, request) if self.cache_enabled else None
        if key and key in self.cache:
            record["cache_hit"] = True
            record["response"] = self.cache[key]
            record["duration_ms"] = 0
            if self.store is not None:
                self.store.append_jsonl("llm_responses.jsonl", record)
            return self.cache[key]
        # The controller charges planning. Charge actual tool generations here,
        # after cache lookup, including ranking and each individual classification.
        if kind != "decide" and self.tool_budget is not None and self.supports_generation:
            self.tool_budget.consume_llm()
        try:
            result = run()
            record["response"] = result
            if key:
                self.cache[key] = result
                if self.cache_path is not None:
                    self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
            return result
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出，控制器照常处理
            record["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            record["duration_ms"] = int((time.monotonic() - started) * 1000)
            if self.store is not None:
                self.store.append_jsonl("llm_responses.jsonl", record)
