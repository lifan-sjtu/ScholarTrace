"""运行元数据与覆盖率汇总（对应 outputs/runs/<run_id>/ 中的清单文件）。"""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .base import NonEmptyStr, SchemaBase


class RunManifest(SchemaBase):
    run_id: NonEmptyStr
    created_at: datetime
    mode: Literal["full", "baseline"]
    # 配置文件的 sha256，便于复现“同配置同结果”。
    config_digest: str | None = None
    git_commit: str | None = None
    # running：运行中；completed：全部目标达成；partial_completed：保留部分结果但未达全部覆盖；
    # coverage_infeasible：程序判定覆盖不可达；budget_exhausted：预算耗尽；
    # provider_unavailable：关键数据源不可用；failed：其他失败。
    status: Literal[
        "running",
        "completed",
        "partial_completed",
        "coverage_infeasible",
        "budget_exhausted",
        "provider_unavailable",
        "failed",
    ] = "running"
    stop_reason: str | None = None
    # 续跑语义：记录从哪个 run 恢复，以及上一次为什么停止。
    resumed_from: str | None = None
    previous_stop_reason: str | None = None
    # 消融开关必须写入 manifest，便于核对历史运行到底跑了哪条路径。
    planning_mode: Literal["rule", "llm"] | None = None
    classification: dict[str, Any] | None = None
    model: str | None = None
    dataset_version: str | None = None


class CoverageSummary(SchemaBase):
    """TASK.md §12 的评测指标；分母为 0 时 value 留空，不做 0/0 猜测。"""

    metrics: dict[str, float | None] = Field(default_factory=dict)
    notes: str | None = None
