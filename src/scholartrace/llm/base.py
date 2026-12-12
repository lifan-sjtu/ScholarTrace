"""LLM 抽象：任何模型实现都只需满足这两个能力。"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


class LLMError(RuntimeError):
    """模型调用失败（网络、协议、内容不可解析）。"""


class LLMConfigError(LLMError):
    """模型凭据或端点缺失。"""


@runtime_checkable
class LLMClient(Protocol):
    def decide(self, context: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
        """根据状态与合法动作返回决策 JSON。"""
        ...

    def complete_json(self, *, system: str, user: str) -> dict[str, Any]:
        """要求模型返回单个 JSON 对象（如引用分类结果）。"""
        ...

    def complete_text(self, *, system: str, user: str) -> str:
        """自由文本生成（如报告草稿；最终报告仍由程序按证据渲染）。"""
        ...
