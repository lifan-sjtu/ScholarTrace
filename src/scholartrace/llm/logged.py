"""模型调用日志：每个请求/响应写入 llm_responses.jsonl，便于过程审计。

包装而非改客户端：任何 LLMClient 实现（OpenAI 兼容端点、离线脚本）都能被记录，
测试里也可以注入不落盘的 store。
"""

from __future__ import annotations

import time
from typing import Any

from ..storage.artifacts import RunStore
from .base import LLMClient


class LoggingLLM:
    def __init__(self, inner: LLMClient, store: RunStore | None = None) -> None:
        self.inner = inner
        self.store = store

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

    def _call(self, kind: str, request: dict[str, Any], run: Any) -> Any:
        started = time.monotonic()
        record: dict[str, Any] = {"kind": kind, "request": request}
        try:
            result = run()
            record["response"] = result
            return result
        except Exception as exc:  # noqa: BLE001 - 记录后原样抛出，控制器照常处理
            record["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            record["duration_ms"] = int((time.monotonic() - started) * 1000)
            if self.store is not None:
                self.store.append_jsonl("llm_responses.jsonl", record)
