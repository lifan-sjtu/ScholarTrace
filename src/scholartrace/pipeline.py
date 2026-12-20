"""把运行产物与工具/控制器装配起来：加载既有状态、构造上下文、启动主循环。"""

from __future__ import annotations

import json
import os
from typing import Any

from pydantic import BaseModel

from .config import Config
from .core.state import ResearchState
from .providers.semantic_scholar import SemanticScholarClient
from .schemas import (
    Author,
    Citation,
    Claim,
    Decision,
    Document,
    Evidence,
    EvidenceGap,
    Paper,
    ScholarVerification,
    WorkflowStage,
)
from .storage.artifacts import RunStore
from .tools.context import ToolContext

_COLLECTIONS: tuple[tuple[str, str, type[BaseModel]], ...] = (
    ("authors.json", "authors", Author),
    ("representative_papers.json", "representative_papers", Paper),
    ("candidate_citations.json", "candidate_citations", Citation),
    ("documents.json", "documents", Document),
    ("evidence.json", "evidence", Evidence),
    ("scholar_verification.json", "verifications", ScholarVerification),
    ("gaps.json", "gaps", EvidenceGap),
    ("claims.json", "claims", Claim),
    ("archived_papers.json", "archived_papers", Paper),
    ("archived_citations.json", "archived_citations", Citation),
    ("archived_documents.json", "archived_documents", Document),
    ("archived_evidence.json", "archived_evidence", Evidence),
)


def _read_jsonl(store: RunStore, name: str) -> list[dict[str, Any]]:
    path = store.run_dir / name
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_state(store: RunStore) -> ResearchState | None:
    """从目录产物重建状态；没有可识别的产物时返回 None。"""

    payload: dict[str, Any] = {"run_id": store.run_id}
    found = False
    for filename, field_name, model in _COLLECTIONS:
        if not store.exists(filename):
            continue
        found = True
        raw = store.read_json(filename)
        items = raw if isinstance(raw, list) else [raw]
        payload[field_name] = [model.model_validate(item) for item in items]
    if not found:
        return None
    if store.exists("revision_history.json"):
        payload["revision_history"] = store.read_json("revision_history.json") or []
    if store.exists("rejected_replacements.json"):
        payload["rejected_replacements"] = store.read_json("rejected_replacements.json") or []

    state = ResearchState.model_validate(payload)
    state.stage = _infer_stage(state)
    state.decisions = [Decision.model_validate(item) for item in _read_jsonl(store, "decision_log.jsonl")]
    if store.exists("run_manifest.json"):
        try:
            manifest = store.read_json("run_manifest.json") or {}
            state.previous_stop_reason = manifest.get("stop_reason")
        except (OSError, ValueError):
            state.previous_stop_reason = None
    state.finished = False
    state.stop_reason = None
    return state


def _infer_stage(state: ResearchState) -> WorkflowStage:
    if not state.authors:
        return WorkflowStage.AUTHOR_DISAMBIGUATION
    if not state.representative_papers:
        return WorkflowStage.REPRESENTATIVE_SELECTION
    if not state.candidate_citations:
        return WorkflowStage.CITATION_DISCOVERY
    if not state.documents:
        return WorkflowStage.FULLTEXT_ACQUISITION
    # 只有少量全文时仍应回到全文获取阶段，不能直接进入引用分析；
    # 否则续跑会跳过剩余下载任务。
    if len(state.documents) < min(8, max(1, len(state.candidate_citations))):
        return WorkflowStage.FULLTEXT_ACQUISITION
    # 有待定位组合或未解决缺口时，说明引用分析尚未完成。
    return WorkflowStage.CITATION_ANALYSIS


def build_context(config: Config, store: RunStore | None = None) -> ToolContext:
    """装配工具上下文；Semantic Scholar 可选，设置 S2_API_KEY 可显著提高限额。"""

    from .llm.client import _load_dotenv_if_available

    _load_dotenv_if_available()
    s2 = SemanticScholarClient(api_key=os.getenv("S2_API_KEY") or None,
                               **({"timeout": 15, "max_retries": 1} if config.classification.reflect else {}))
    if config.agent.candidate_snapshot:
        from .providers.snapshot import SnapshotGraph

        graph = SnapshotGraph(config.run.output_root, config.agent.candidate_snapshot)
        return ToolContext(config, store=store, semantic_scholar=s2, openalex=graph)
    pdf_dir = store.run_dir / "pdfs" if store and config.agent.strict_llm else None
    return ToolContext(config, store=store, semantic_scholar=s2, pdf_dir=pdf_dir)
