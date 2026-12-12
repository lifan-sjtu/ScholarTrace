"""工具协议与注册表。

约束（TASK.md §8）：
- 模型只能看到当前阶段允许的工具；
- 非法工具/参数不执行；
- 工具异常统一转为可记录的失败结果。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..schemas import SchemaBase, WorkflowStage


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    description: str
    input_schema: dict[str, Any]
    # 允许调用的阶段；tuple 便于冻结。
    stages: tuple[WorkflowStage, ...]
    # 是否计入 max_search_calls（外部检索类工具）。
    search: bool = False


class ToolResult(SchemaBase):
    tool: str
    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class Tool(Protocol):
    spec: ToolSpec

    def run(self, arguments: dict[str, Any], state: Any) -> ToolResult:
        ...


class ToolRegistry:
    def __init__(self, tools: Iterable[Tool] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools or ():
            self.register(tool)

    def register(self, tool: Tool) -> None:
        name = tool.spec.name
        if name in self._tools:
            raise ValueError(f"工具重复注册：{name}")
        self._tools[name] = tool

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def schemas(self, stage: WorkflowStage | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for tool in self._tools.values():
            if stage is not None and stage not in tool.spec.stages:
                continue
            items.append(
                {
                    "name": tool.spec.name,
                    "description": tool.spec.description,
                    "parameters": tool.spec.input_schema,
                }
            )
        return items

    def execute(self, name: str, arguments: dict[str, Any], state: Any) -> ToolResult:
        tool = self.get(name)
        if tool is None:
            return ToolResult(tool=name, ok=False, error=f"未注册的工具：{name}")

        properties = tool.spec.input_schema.get("properties", {})
        required = tool.spec.input_schema.get("required", [])
        missing = [key for key in required if key not in arguments]
        if missing:
            return ToolResult(tool=name, ok=False, error=f"缺少必填参数：{missing}")
        extra = [key for key in arguments if key not in properties]
        if extra:
            return ToolResult(tool=name, ok=False, error=f"参数未在 schema 中声明：{extra}")

        try:
            return tool.run(arguments, state)
        except Exception as exc:  # noqa: BLE001 - 工具失败必须变成可审计结果
            return ToolResult(tool=name, ok=False, error=f"{type(exc).__name__}: {exc}")
