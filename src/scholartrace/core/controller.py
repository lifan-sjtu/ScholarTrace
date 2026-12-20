"""主控循环（TASK.md §8 伪代码的显式实现）。

程序负责：校验决策、执行工具、扣预算、写日志、保存 checkpoint。
模型只负责“提议下一步”，永远不能直接修改已核验事实。
"""

from __future__ import annotations

from typing import Any

from ..config import Config
from ..llm.base import LLMClient, LLMError
from ..research.coverage import analyze_coverage
from ..schemas import (
    ActionName,
    Author,
    Citation,
    Claim,
    Decision,
    Document,
    Evidence,
    EvidenceGap,
    GapStatus,
    GapType,
    Paper,
    ScholarVerification,
    WorkflowStage,
)
from ..storage.artifacts import RunStore
from ..tools.base import ToolRegistry, ToolResult
from .budget import Budget
from .state import ResearchState

# 每个集合对应的实体类与主键字段；新增实体时在此登记。
_COLLECTIONS: tuple[tuple[str, type, str], ...] = (
    ("authors", Author, "author_id"),
    ("representative_papers", Paper, "paper_id"),
    ("candidate_citations", Citation, "citation_id"),
    ("documents", Document, "document_id"),
    ("evidence", Evidence, "evidence_id"),
    ("verifications", ScholarVerification, "author_id"),
    ("gaps", EvidenceGap, "gap_id"),
    ("claims", Claim, "claim_id"),
)


class InvalidDecision(ValueError):
    """模型输出不合法（未知工具、阶段不允许、参数缺失）。"""


# 分阶段步数上限：单阶段被模型/策略反复调用时，强制推进而不是吃光全局预算。
DEFAULT_STAGE_LIMITS: dict[str, int] = {
    "author_disambiguation": 8,
    "representative_selection": 10,
    "citation_discovery": 45,
    "fulltext_acquisition": 50,
    "citation_analysis": 75,
    "scholar_verification": 10,
    "synthesis": 15,
    "reporting": 10,
}

_STAGE_ORDER: tuple[WorkflowStage, ...] = (
    WorkflowStage.INPUT,
    WorkflowStage.AUTHOR_DISAMBIGUATION,
    WorkflowStage.REPRESENTATIVE_SELECTION,
    WorkflowStage.CITATION_DISCOVERY,
    WorkflowStage.FULLTEXT_ACQUISITION,
    WorkflowStage.CITATION_ANALYSIS,
    WorkflowStage.SCHOLAR_VERIFICATION,
    WorkflowStage.SYNTHESIS,
    WorkflowStage.REPORTING,
)


class Controller:
    def __init__(
        self,
        *,
        config: Config,
        registry: ToolRegistry,
        llm: LLMClient,
        budget: Budget | None = None,
        store: RunStore | None = None,
    ) -> None:
        self.config = config
        self.registry = registry
        self.llm = llm
        self.budget = budget or Budget(config.run.budget)
        from ..llm.logged import LoggingLLM

        if config.agent.strict_llm and isinstance(llm, LoggingLLM):
            llm.tool_budget = self.budget
        self.store = store
        self._last_observation: dict[str, Any] = {}
        self._last_decision: dict[str, Any] = {}
        self._last_pending_pairs: list[dict[str, Any]] = []
        self._stage_used: dict[str, int] = {}
        from ..llm.policy import HeuristicPolicy

        self._policy = HeuristicPolicy(config)
        self.decision_source = "llm"
        self._last_result_id: str | None = None

    def _advance_stage(self, state: ResearchState, step: int, reason: str) -> bool:
        """记录一条 advance_stage 决策并进入下一阶段；无下一阶段时返回 False。"""

        index = _STAGE_ORDER.index(state.stage) if state.stage in _STAGE_ORDER else -1
        if index < 0 or index + 1 >= len(_STAGE_ORDER):
            return False
        current = state.stage.value
        following = _STAGE_ORDER[index + 1]
        decision = Decision(
            decision_id=f"d{step:04d}",
            step=step,
            stage=state.stage,
            action="advance_stage",
            arguments={"from": current, "to": following.value},
            reason=reason,
            budget_before=self.budget.snapshot(),
            budget_after=self.budget.snapshot(),
            decision_source="system",
        )
        state.decisions.append(decision)
        if self.store is not None:
            self.store.append_jsonl("decision_log.jsonl", decision)
        state.stage = following
        self._last_observation = {
            "tool": "advance_stage",
            "ok": True,
            "data": {"from": current, "to": following.value},
        }
        self._last_decision = {"action": "advance_stage", "arguments": decision.arguments}
        return True

    def _enforce_stage_budget(self, state: ResearchState, step: int) -> bool:
        """当前阶段步数超限时，记录一条决策并强制进入下一阶段。"""

        limits = {**DEFAULT_STAGE_LIMITS, **{str(k): int(v) for k, v in self.config.run.stage_limits.items()}}
        current = state.stage.value
        limit = limits.get(current)
        used = self._stage_used.get(current, 0)
        if not limit or used < limit:
            return False
        if state.stage not in _STAGE_ORDER:
            return False
        index = _STAGE_ORDER.index(state.stage)
        if index + 1 >= len(_STAGE_ORDER):
            # 终末阶段没有“下一阶段”，不能越界；记录真实停止原因并结束。
            state.finished = True
            state.stop_reason = f"budget_exhausted_in_terminal_stage:{current}"
            decision = Decision(
                decision_id=f"d{step:04d}",
                step=step,
                stage=state.stage,
                action="budget_exhausted",
                arguments={"stage": current, "used": used, "limit": limit},
                reason=f"阶段 {current} 已用 {used} 步（上限 {limit}），且已是终末阶段，停止运行",
                budget_before=self.budget.snapshot(),
                budget_after=self.budget.snapshot(),
                decision_source="system",
            )
            state.decisions.append(decision)
            if self.store is not None:
                self.store.append_jsonl("decision_log.jsonl", decision)
            return False
        following = _STAGE_ORDER[index + 1].value
        return self._advance_stage(
            state,
            step,
            (
                f"阶段 {current} 已用 {used} 步（上限 {limit}），强制推进到 {following}，"
                "避免单阶段耗尽全局预算"
            ),
        )

    def _pending_verifications(self, state: ResearchState) -> list[str]:
        """证据中出现、但尚未核验过身份的知名学者候选。"""

        verified = {record.author_id for record in state.verifications}
        pending = {
            author_id
            for item in state.evidence
            for author_id in item.notable_author_ids
            if author_id not in verified
        }
        return sorted(pending)

    # ---- 主循环 ---------------------------------------------------------

    def run(self, state: ResearchState) -> ResearchState:
        failures = 0
        no_op_streak = 0
        fallback_streak = 0
        force_fallback = False
        while not state.finished and self.budget.available():
            self.budget.start_step()
            step = self.budget.used.steps - 1
            before = self.budget.snapshot()

            if self._enforce_stage_budget(state, step) or state.finished:
                continue
            if (
                state.stage is WorkflowStage.SCHOLAR_VERIFICATION
                and not self._pending_verifications(state)
            ):
                if self._advance_stage(state, step, "没有待核验的知名引用者，进入结论合成阶段"):
                    continue
            actions = self.registry.schemas(state.stage)
            if self.config.agent.strict_llm:
                actions = self._available_actions(state, actions)
            context = self._context(state, actions)
            if self.decision_source == "llm" and (not force_fallback or self.config.agent.strict_llm):
                self.budget.consume_llm()

            source_override: str | None = None
            try:
                if force_fallback and not self.config.agent.strict_llm:
                    # 模型连续失败：改用控制器的确定性建议推进一步（日志标 system），
                    # 避免整个运行因为几次无效输出而中止。
                    raw = self._recommend(state, actions, context)
                    if raw is None:
                        state.finished = True
                        state.stop_reason = "no_progress: 模型连续失败且没有可用的确定性建议"
                        break
                    source_override = "system"
                    force_fallback = False
                    fallback_streak += 1
                    # 不清零 no_op_streak：回退动作若仍是 no_op，要继续累计到 8 次才会停止，
                    # 否则“回退→no_op→再回退”会一直循环到预算耗尽。
                else:
                    raw = self.llm.decide(context, actions)
                decision = self._validate(raw, state, step)
                if source_override:
                    decision.decision_source = source_override
                    decision.reason = f"模型连续失败，系统回退到确定性建议：{decision.reason}"
            except LLMError as exc:
                state.finished = True
                state.stop_reason = f"llm_error: {exc}"
                break
            except InvalidDecision as exc:
                self._last_observation = {"ok": False, "error": str(exc), "data": {}}
                failures += 1
                self.budget.record_retry()
                if failures >= self.config.run.budget.max_retries:
                    state.finished = True
                    state.stop_reason = f"invalid_model_output: {exc}"
                continue

            spec = self.registry.get(decision.action)
            if spec is not None and spec.spec.search:
                if not self.budget.remaining()["search_calls"]:
                    state.finished = True
                    state.stop_reason = "budget_exhausted: search_calls"
                    break
                self.budget.consume_search()

            result = self.registry.execute(decision.action, decision.arguments, state)
            self._last_observation = {
                "tool": result.tool,
                "ok": result.ok,
                "error": result.error,
                "data": _trim_observation(result.data),
            }
            decision.budget_before = before
            decision.budget_after = self.budget.snapshot()
            decision.result_id = f"obs-{step:04d}"
            self._last_result_id = decision.result_id
            self._stage_used[decision.stage.value if decision.stage else state.stage.value] = (
                self._stage_used.get(decision.stage.value if decision.stage else state.stage.value, 0) + 1
            )
            state.decisions.append(decision)
            self._last_decision = {"action": decision.action, "arguments": decision.arguments}

            progressed = self._apply(state, decision, result)
            self._log(state, decision, result)

            observed = self._last_observation.get("data") if isinstance(self._last_observation, dict) else {}
            if isinstance(observed, dict) and observed.get("no_op"):
                no_op_streak += 1
                if no_op_streak >= 8:
                    state.finished = True
                    state.stop_reason = "stagnation: 连续 8 步调用均被幂等跳过，模型陷入重复"
                elif no_op_streak >= 3:
                    # 连续几次都在重复已有动作：下一步改用确定性建议，把运行拉回有效工作。
                    force_fallback = True
            else:
                no_op_streak = 0

            if not result.ok:
                progressed = False
            # 只有状态真正标记 finished 才退出；被覆盖守卫拦截的 finish
            # 只返回 no_op 提示，不能因为 action 名字就结束运行。
            if state.finished:
                break
            if progressed:
                # 只有真正产生新进展才清零，避免“失败→重试→失败”被误判为正常。
                failures = 0
                fallback_streak = 0
            else:
                failures += 1
                if failures >= self.config.run.budget.max_retries:
                    if self.config.agent.strict_llm or fallback_streak >= 20:
                        state.finished = True
                        state.stop_reason = f"no_progress: {result.error or decision.action}"
                    else:
                        failures = 0
                        force_fallback = True
            if self.store is not None:
                self.store.save_checkpoint(state, self.budget.snapshot())

        if not state.finished:
            state.stop_reason = state.stop_reason or "budget_exhausted"
        if self.store is not None:
            self.store.save_checkpoint(state, self.budget.snapshot())
        return state

    def _available_actions(self, state, actions):
        """Mask redundant operations while downloaded evidence is still being processed."""
        blocked = set()
        if state.pending_pairs() or any(not e.reason for e in state.evidence):
            blocked.update({"find_open_version", "finish"})
        if state.candidate_citations and self._finish_blocked(state):
            blocked.add("finish")
        if not state.pending_pairs():
            blocked.update({"locate_citation", "match_reference", "review_document"})
        elif any(a["name"] == "review_document" for a in actions):
            blocked.update({"locate_citation", "match_reference"})
        if not any(not e.reason for e in state.evidence):
            blocked.add("classify_citation")
        if not self._pending_verifications(state):
            blocked.add("verify_scholar")
        else:
            blocked.add("finish")
        if state.representative_papers and all(
            any(c.cited_paper_id == p.paper_id for c in state.candidate_citations)
            for p in state.representative_papers
        ):
            blocked.add("collect_citations")
        if any(a["name"] == "revise_selection" for a in actions):
            replanning = self.config.run.selection.replanning
            report = self._coverage_report(state)
            revisions = len(getattr(state, "revision_history", []))
            per_paper_deficit = any(key != "total" for key in report["deficits"])
            if (
                not replanning.enabled
                or not per_paper_deficit
                or revisions >= replanning.max_revisions
            ):
                blocked.add("revise_selection")
        return [a for a in actions if a["name"] not in blocked]

    def _recommend(
        self, state: ResearchState, actions: list[dict[str, Any]], context: dict[str, Any]
    ) -> dict[str, Any] | None:
        """用确定性策略给出下一步建议；模型优先执行，偏离时需说明理由。"""

        try:
            # The planner needs complete work queues even when the model sees a short window.
            planner_context = context
            if self.decision_source != "rule":
                planner_context = {
                    **context,
                    "citations": [c.model_dump(mode="json") for c in state.candidate_citations],
                    "evidence": [e.model_dump(mode="json") for e in state.evidence],
                }
            recommendation = self._policy.decide(planner_context, actions)
        except Exception:  # noqa: BLE001 - 建议只是辅助信息，失败不应影响主循环
            return None
        if not isinstance(recommendation, dict):
            return None
        if recommendation.get("action") == ActionName.FINISH.value and self._finish_blocked(state):
            # 策略建议结束但覆盖不足：改成“继续补全文/处理待定位组合”，避免模型被建议带偏。
            fallback = self._continue_recommendation(state)
            if fallback is not None:
                return fallback
        return {
            "action": recommendation.get("action"),
            "arguments": recommendation.get("arguments") or {},
            "reason": recommendation.get("reason") or "",
        }

    def _continue_recommendation(self, state: ResearchState) -> dict[str, Any] | None:
        def allowed(name: str) -> bool:
            tool = self.registry.get(name)
            return tool is not None and state.stage in tool.spec.stages

        # 全局文档数达到阈值后，仍优先补齐代表作之间的最低覆盖。
        # 否则续跑会直接处理已有文档的 pending_pairs，导致某篇代表作长期没有全文。
        report = self._coverage_report(state)
        needs_balancing = bool(report["deficits"])
        if needs_balancing and allowed("find_open_version"):
            exhausted = {
                gap.target_id
                for gap in state.gaps
                if gap.type == GapType.FULLTEXT_UNAVAILABLE and gap.target_id
            } | {document.paper_id for document in state.documents}
            try:
                batch = self._policy._pick_fulltext_batch(
                    [item.model_dump(mode="json") for item in state.candidate_citations],
                    [item.model_dump(mode="json") for item in state.documents],
                    papers=[paper.model_dump(mode="json") for paper in state.representative_papers],
                    limit=3,
                    exclude=exhausted,
                )
            except Exception:  # noqa: BLE001 - 建议失败不影响主循环
                batch = []
            if batch:
                return {
                    "action": "find_open_version",
                    "arguments": {"paper_ids": batch} if len(batch) > 1 else {"paper_id": batch[0]},
                    "reason": "代表作全文覆盖不均衡，优先补齐每篇代表作的最低全文数量",
                }

        pending = state.pending_pairs()
        if pending and allowed("locate_citation"):
            first = pending[0]
            cite = next(
                (
                    item
                    for item in state.candidate_citations
                    if item.citing_paper_id == first.get("paper_id")
                    and item.cited_paper_id == first.get("cited_paper_id")
                ),
                None,
            )
            if cite is not None and cite.reference_marker and allowed("match_reference"):
                return {
                    "action": "match_reference",
                    "arguments": {
                        "document_id": first.get("document_id"),
                        "paper_id": first.get("cited_paper_id"),
                    },
                    "reason": "覆盖不足：先用参考文献编号定位待处理组合",
                }
            return {
                "action": "locate_citation",
                "arguments": {
                    "document_id": first.get("document_id"),
                    "paper_id": first.get("cited_paper_id"),
                },
                "reason": "覆盖不足：先定位待处理组合的引用句",
            }
        exhausted = {
            gap.target_id
            for gap in state.gaps
            if gap.type == GapType.FULLTEXT_UNAVAILABLE and gap.target_id
        } | {document.paper_id for document in state.documents}
        try:
            batch = self._policy._pick_fulltext_batch(  # noqa: SLF001 - 复用同一套批次选择逻辑
                [item.model_dump(mode="json") for item in state.candidate_citations],
                [item.model_dump(mode="json") for item in state.documents],
                papers=[paper.model_dump(mode="json") for paper in state.representative_papers],
                limit=3,
                exclude=exhausted,
            )
        except Exception:  # noqa: BLE001 - 建议失败不影响主循环
            batch = []
        if batch and allowed("find_open_version"):
            return {
                "action": "find_open_version",
                "arguments": {"paper_ids": batch} if len(batch) > 1 else {"paper_id": batch[0]},
                "reason": "覆盖不足：继续获取候选引用的开放全文",
            }
        return None

    def _context(self, state: ResearchState, actions: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """给模型/策略看到的精简状态：集合计数 + 有限摘要 + 最近一次观察。"""

        pending = state.pending_pairs()[:15]
        self._last_pending_pairs = pending
        context = {
            "state": state.summary(),
            "remaining_budget": self.budget.remaining(),
            "target": self.config.target.model_dump(mode="json"),
            "authors": [
                {
                    "author_id": author.author_id,
                    "name": author.name,
                    "identity_status": author.identity_status.value,
                }
                for author in state.authors
            ],
            "papers": [
                {
                    "paper_id": paper.paper_id,
                    "title": paper.title,
                    "year": paper.year,
                    "citation_count": paper.citation_count,
                    "evidence_count": sum(
                        1
                        for item in state.evidence
                        if any(
                            cite.citation_id == item.citation_id
                            and cite.cited_paper_id == paper.paper_id
                            for cite in state.candidate_citations
                        )
                    ),
                    "document_count": sum(
                        1
                        for document in state.documents
                        if any(
                            cite.citing_paper_id == document.paper_id
                            and cite.cited_paper_id == paper.paper_id
                            for cite in state.candidate_citations
                        )
                    ),
                }
                for paper in state.representative_papers
            ],
            "documents": [
                {
                    "document_id": doc.document_id,
                    "paper_id": doc.paper_id,
                    "parse_status": doc.parse_status.value,
                }
                for doc in state.documents
            ],
            "papers_without_citations": [
                {"paper_id": paper.paper_id, "title": paper.title}
                for paper in state.representative_papers
                if not any(cite.cited_paper_id == paper.paper_id for cite in state.candidate_citations)
            ],
            "citations_total": len(state.candidate_citations),
            "citations": [
                {
                    "citation_id": cite.citation_id,
                    "cited_paper_id": cite.cited_paper_id,
                    "citing_paper_id": cite.citing_paper_id,
                    "reference_marker": cite.reference_marker,
                    "team_relation": cite.team_relation,
                    "retrieval_signal": cite.retrieval_signal,
                    "title": cite.citing_title[:125],
                    "recheck": cite.citing_paper_id.removeprefix("openalex:") in self.config.run.selection.check_citing_ids,
                }
                for cite in (state.candidate_citations if self.decision_source == "rule" else self._relevant_citations(
                    state, only_new=self.config.agent.strict_llm,
                    cap=min(self.config.run.selection.fulltext_checks_per_paper,
                            self.config.run.selection.fulltext_per_paper_cap)
                    if self.config.agent.strict_llm else None))
            ],
            "evidence": [
                {
                    "evidence_id": item.evidence_id,
                    "citation_id": item.citation_id,
                    "page": item.page,
                    "citation_types": [value.value for value in item.citation_types],
                    "sentiment": item.sentiment.value,
                    "included": item.included,
                    "notable_author_ids": item.notable_author_ids,
                    "reason": item.reason,
                    "quote": (item.quote or "")[:350],
                }
                for item in (state.evidence if self.decision_source == "rule" else ([e for e in state.evidence if not e.reason][:12] + [e for e in state.evidence if e.reason][-4:]))
            ],
            "verifications": [
                {
                    "author_id": record.author_id,
                    "status": record.status.value,
                    "title_or_award": record.title_or_award,
                    "organization": record.organization,
                }
                for record in state.verifications
            ],
            "claims": [{"claim_id": claim.claim_id, "text": claim.text} for claim in state.claims],
            "pending_pairs": pending,
            "exhausted_downloads": [g.target_id for g in state.gaps
                                    if g.type == GapType.FULLTEXT_UNAVAILABLE and g.status == GapStatus.EXHAUSTED],
            "exhausted_pairs": [
                gap.target_id
                for gap in state.gaps
                if gap.status == GapStatus.EXHAUSTED
                and gap.type in {GapType.SEMANTIC_UNCLEAR, GapType.REFERENCE_AMBIGUOUS}
            ],
            "last_observation": self._last_observation,
            "last_decision": self._last_decision,
            "next_step_hint": "" if self.config.agent.strict_llm else self._next_step_hint(),
        }
        # 借鉴 paper-qa 的 EnvironmentState.status：每步给一行确定计数，便于模型判断“还差多少”。
        open_gaps = sum(1 for gap in state.gaps if gap.status == GapStatus.OPEN)
        classified = sum(1 for item in state.evidence if item.reason)
        context["status"] = (
            f"Status: papers={len(state.representative_papers)} | "
            f"candidates={len(state.candidate_citations)} | documents={len(state.documents)} | "
            f"evidence={len(state.evidence)} | classified={classified} | "
            f"claims={len(state.claims)} | open_gaps={open_gaps}"
        )
        if self.config.agent.strict_llm:
            context.pop("next_step_hint", None)
            downloaded = {doc.paper_id for doc in state.documents}
            selection = self.config.run.selection
            report = self._coverage_report(state)
            for paper in context["papers"]:
                info = report["per_paper"].get(paper["paper_id"], {})
                paper.update(
                    {
                        "valid_documents": info.get("valid_documents", 0),
                        "target_documents": info.get("target_documents", 0),
                        "coverage_deficit": info.get("deficit", 0),
                        "remaining_candidates": info.get("remaining_candidates", 0),
                    }
                )
            context["coverage_status"] = report["status"]
            context["coverage_totals"] = report["totals"]
            context["replanning"] = {
                **selection.replanning.model_dump(mode="json"),
                "revision_count": len(getattr(state, "revision_history", [])),
                "archived_papers": len(getattr(state, "archived_papers", [])),
            }
            cap = min(selection.fulltext_checks_per_paper, selection.fulltext_per_paper_cap)
            full = set()
            for paper in context["papers"]:
                paper["remaining_downloads"] = max(0, cap - paper["document_count"])
                if not paper["remaining_downloads"]:
                    full.add(paper["paper_id"])
            context["citations"] = [c for c in context["citations"]
                                    if c["citing_paper_id"] not in downloaded and c["cited_paper_id"] not in full]
            # Keep the interleaving within each group. Targets still below their
            # minimum must remain visible even after several successful batches.
            needed = {p["paper_id"] for p in context["papers"]
                      if p["document_count"] < selection.min_documents_per_paper}
            if selection.independent_search:
                context["citations"] = self._reading_order(context["citations"], context["papers"],
                                                            selection.min_documents_per_paper)
                context["allocation"] = "各组先补最低全文，额外名额按剩余方法线索与可核署名动态分配，优先补查缺证的工作。"
            else:
                context["citations"].sort(key=lambda item: item["cited_paper_id"] not in needed)
            context["citations"] = [] if pending else context["citations"][:20]
            context["citations"] = self._shared_slots(context["citations"], state, context["papers"])
            if needed and selection.independent_search:
                under = [c for c in context["citations"] if c["cited_paper_id"] in needed]
                if under:
                    context["citations"] = under
            context["evidence"] = [item for item in context["evidence"] if not item["reason"]]
            if context["evidence"]:
                context["citations"] = []
                context["required_classification"] = [item["evidence_id"] for item in context["evidence"]]
                context["allocation"] = "当前禁止下载，先用 classify_citation 处理 required_classification 中的编号。"
            slots = {p["paper_id"]: p["remaining_downloads"] for p in context["papers"]}
            for candidate in context["citations"]:
                if selection.independent_search:
                    candidate["group_slots"] = slots.get(candidate["cited_paper_id"], 0)
                candidate.pop("citing_paper_id")
                if not selection.check_citing_ids:
                    candidate.pop("recheck")
            for paper in context["papers"]:
                paper["needed_documents"] = max(0, selection.min_documents_per_paper - paper["document_count"])
            context["pending_pairs"] = [{"document_id": item["document_id"], "cited_title": item["cited_title"]}
                                        for item in pending]
            if pending:
                context["last_observation"] = {key: self._last_observation.get(key) for key in ("tool", "ok", "error")}
            context["pending_verifications"] = self._pending_verifications(state)
            context["recent_gaps"] = [{"target": g.target_id, "reason": g.reason} for g in state.gaps[-5:]]
            context["candidate_snapshot"] = self.config.agent.candidate_snapshot
            context["selection"] = self.config.run.selection.model_dump()
            if actions is not None and state.candidate_citations:
                context = {"finish_allowed": any(a["name"] == "finish" for a in actions),
                           "coverage_deficits": self._coverage_deficits(state), **context}
        elif actions is not None:
            context["recommended_action"] = self._recommend(state, actions, context)
        return context

    @staticmethod
    def _reading_order(candidates, papers, minimum):
        """Interleave under-covered groups before offering extra slots by signal strength."""
        counts = {p["paper_id"]: p["document_count"] for p in papers}
        groups = {}
        for row in candidates:
            groups.setdefault(row["cited_paper_id"], []).append(row)

        def rank(row):
            return (row["team_relation"] != "disjoint",
                    row["retrieval_signal"] not in {"action", "methodology", "probe_method"})

        queue = []
        for pid, rows in groups.items():
            n = counts.get(pid, 0)
            for i, row in enumerate(sorted(rows, key=rank)):
                if n < minimum:
                    if i >= minimum - n:
                        continue
                    key = (0, i, n, *rank(row))
                else:
                    key = (1, *rank(row), i, n)
                queue.append((key, row))
        return [r for _, r in sorted(queue, key=lambda item: item[0])]

    @staticmethod
    def _shared_slots(rows, state, papers):
        # Bound the entire visible batch, including aliases for shared citing papers.
        remaining = {p["paper_id"]: p["remaining_downloads"] for p in papers}
        groups = {}
        for c in state.candidate_citations:
            groups.setdefault(c.citing_paper_id, set()).add(c.cited_paper_id)
        visible = []
        seen = set()
        for row in rows:
            pid = row["citing_paper_id"]
            targets = groups[pid] & remaining.keys()
            if pid in seen or any(remaining[k] <= 0 for k in targets):
                continue
            visible.append(row)
            seen.add(pid)
            for k in targets:
                remaining[k] -= 1
        return visible

    @staticmethod
    def _relevant_citations(state: ResearchState, *, only_new: bool = False, cap: int | None = None) -> list[Any]:
        """按代表作均衡挑选候选引用，避免上下文被第一篇的 50 条占满。

        每篇代表作最多保留 15 条；与当前文档/证据相关的引用优先，
        其余按原顺序补齐。这样模型和策略都能看到三篇代表作的候选，
        才能做出“换一篇代表作继续查”的决策。
        """

        pending = {(pair["document_id"], pair["cited_paper_id"]) for pair in state.pending_pairs()}
        indexed_docs = {doc.document_id: doc.paper_id for doc in state.documents}
        evidence_keys = set()
        by_id = {cite.citation_id: cite for cite in state.candidate_citations}
        for evidence in state.evidence:
            cite = by_id.get(evidence.citation_id)
            if cite is not None:
                evidence_keys.add((evidence.document_id, cite.cited_paper_id))

        def related(cite: Any) -> bool:
            doc_id = next(
                (item for item, paper_id in indexed_docs.items() if paper_id == cite.citing_paper_id),
                None,
            )
            return doc_id is not None and (doc_id, cite.cited_paper_id) in (pending | evidence_keys)

        per_paper = 15
        buckets: dict[str, list[Any]] = {}
        for cite in state.candidate_citations:
            buckets.setdefault(cite.cited_paper_id, []).append(cite)

        exhausted = {g.target_id for g in state.gaps
                     if g.type == GapType.FULLTEXT_UNAVAILABLE and g.status == GapStatus.EXHAUSTED}
        if only_new:
            exhausted.update(indexed_docs.values())
            from ..research.coverage import _canonical_citers, normalize_id

            aliases = _canonical_citers(state.candidate_citations)
            occupied = {aliases.get(normalize_id(k), normalize_id(k)) for k in indexed_docs.values()}
            exhausted.update(c.citing_paper_id for c in state.candidate_citations
                             if aliases.get(normalize_id(c.citing_paper_id)) in occupied)
            if cap is not None:
                # One selected PDF consumes a slot for every target it cites.
                downloaded = set(indexed_docs.values())
                for group in buckets.values():
                    linked = {c.citing_paper_id for c in group}
                    if len(linked & downloaded) >= cap:
                        exhausted.update(linked)
        ranked = []
        for items in buckets.values():
            items = [i for i in items if i.citing_paper_id not in exhausted]
            prioritized = [item for item in items if related(item)] + [
                item for item in items if not related(item)
            ]
            ranked.extend(enumerate(prioritized[:per_paper]))
        # Interleave targets so a short context still shows candidates from each paper.
        return [c for _, c in sorted(ranked, key=lambda pair: pair[0])[:60]]

    def _next_step_hint(self) -> str:
        """针对常见停滞给出确定性提示，避免模型重复同一次成功调用。"""

        action = str(self._last_decision.get("action") or "")
        observation = self._last_observation.get("data") or {}
        if action == "search_author" and observation.get("candidates"):
            best = observation["candidates"][0]
            return (
                f"上一步 search_author 已返回候选，禁止再次调用 search_author；"
                f"请调用 verify_author，author_id={best.get('author_id')}（name_score={best.get('name_score')}，"
                f"institution_match={best.get('institution_match')}）"
            )
        if action == "select_papers" and observation.get("papers"):
            return "代表作已选定（见 last_observation.papers），禁止重复 select_papers；下一步 collect_citations。"
        if action == "search_publications":
            return "作品列表已返回，禁止重复 search_publications；下一步 select_papers 选代表作。"
        if action == "collect_citations":
            remaining = observation.get("remaining_papers") or []
            if remaining:
                first = remaining[0]
                return (
                    f"还有 {len(remaining)} 篇代表作未收集引用；下一步 collect_citations，"
                    f"paper_id={first.get('paper_id')}（{str(first.get('title') or '')[:40]}），"
                    f"禁止对已收集论文重复 collect_citations。"
                )
            citing = sorted(
                {
                    str(item.get("citing_paper_id"))
                    for item in observation.get("candidate_citations") or []
                    if item.get("citing_paper_id")
                }
            )
            example = citing[0] if citing else "openalex:W..."
            return (
                "候选引用已收集完成；下一步对候选引用中的 citing_paper_id 调 find_open_version"
                f"（例如 paper_id={example}），禁止传代表作 id。"
            )
        if action == "find_open_version" and observation.get("documents"):
            return "全文已解析，禁止重复 find_open_version；下一步 locate_citation（数字引用先 match_reference）。"
        if action == "match_reference" and observation.get("reference_marker"):
            return f"参考文献编号已匹配为 {observation['reference_marker']}；下一步先用该 reference_marker 调 locate_citation。"
        if observation.get("no_op"):
            pairs = self._last_pending_pairs
            first = pairs[0] if pairs else {}
            tail = (
                f"；下一步处理 pending_pairs 第一项：document_id={first.get('document_id')}、"
                f"cited_paper_id={first.get('cited_paper_id')}（先 locate_citation）"
                if first
                else ""
            )
            return f"上一步 {action} 返回 no_op（{observation.get('message') or ''}），该目标无需重复，禁止再次调用{tail}。"
        pairs = self._last_pending_pairs
        if pairs:
            first = pairs[0]
            return (
                f"尚未处理的引用组合：document_id={first.get('document_id')}，"
                f"paper_id={first.get('cited_paper_id')}（{first.get('cited_title')}）；"
                "先 match_reference（数字引用样式）或直接 locate_citation，禁止重复已完成的组合。"
            )
        return ""

    # ---- 校验与执行 -----------------------------------------------------

    def _coverage_report(self, state: ResearchState) -> dict[str, Any]:
        """统一覆盖口径；控制器、结束判定与报告都使用同一份计算。"""

        return analyze_coverage(state, self.config)

    def _coverage_deficits(self, state):
        return self._coverage_report(state)["deficits"]

    def _validate(self, raw: Any, state: ResearchState, step: int) -> Decision:
        if not isinstance(raw, dict):
            raise InvalidDecision("模型输出必须是 JSON 对象")
        action = str(raw.get("action") or "").strip()
        if not action:
            raise InvalidDecision("缺少 action")
        spec = self.registry.get(action)
        if spec is None:
            raise InvalidDecision(f"未知工具：{action}")
        if self.config.agent.strict_llm and not self._available_actions(state, [{"name": action}]):
            if action == "find_open_version" and any(not e.reason for e in state.evidence):
                first = next(e.evidence_id for e in state.evidence if not e.reason)
                raise InvalidDecision(f"先执行 classify_citation，evidence_id={first}，完成前不可下载")
            if action == "finish" and (missing := self._coverage_deficits(state)):
                raise InvalidDecision(f"禁止 finish，全文覆盖未达标，仍缺篇数 {missing}。总数不能抵消单篇缺额。")
            raise InvalidDecision(f"当前没有适用该工具的任务：{action}")
        if state.stage not in spec.spec.stages:
            raise InvalidDecision(f"阶段 {state.stage.value} 不允许工具 {action}")

        arguments = raw.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise InvalidDecision("arguments 必须是对象")
        expected = raw.get("expected_result")
        if action == "finish" and "expected_result" in arguments:
            arguments = arguments.copy()
            nested = arguments.pop("expected_result")
            expected = expected or str(nested)
        missing = [key for key in spec.spec.input_schema.get("required", []) if key not in arguments]
        if missing:
            raise InvalidDecision(f"缺少必填参数：{missing}")

        return Decision(
            decision_id=f"d{step:04d}",
            step=step,
            stage=state.stage,
            action=action,
            arguments=arguments,
            reason=str(raw.get("reason") or ""),
            expected_result=expected,
            decision_source=self.decision_source,
            # 模型做决定时看到的上一条观察（没有则为空）。
            observation_ids=[self._last_result_id] if getattr(self, "_last_result_id", None) else [],
            # 模型没有给出候选时，如实记录“当时可选的其他动作”，便于复核它为何不选。
            alternatives=[str(item) for item in (raw.get("alternatives") or [])]
            or [
                str(item["name"])
                for item in self.registry.schemas(state.stage)
                if item.get("name") and item["name"] != action
            ],
        )

    def _finish_blocked(self, state: ResearchState) -> bool:
        """引用分析阶段覆盖不足时，不允许模型提前 finish。

        允许结束的条件（满足其一）：
        1. 文档总数 ≥ ``selection.min_documents``，每篇代表作的全文 ≥
           ``selection.min_documents_per_paper``，且至少 2 篇代表作有正文证据；
        2. 候选引用已经“尝试完”：没有待处理组合，且每个还没有全文的引用论文
           要么已标记“全文不可得”，要么其代表作已达到全文调度上限。
        否则把“继续下载/定位”的提示返回给模型，避免只分析几篇就结束。
        """

        if state.stage in {WorkflowStage.AUTHOR_DISAMBIGUATION, WorkflowStage.REPRESENTATIVE_SELECTION}:
            # 还没收集候选引用，允许因为“找不到作者/代表作”提前结束。
            return False
        selection = self.config.run.selection
        report = self._coverage_report(state)
        doc_papers = {doc.paper_id for doc in state.documents}
        docs_per_paper = {
            paper.paper_id: len({cite.citing_paper_id for cite in state.candidate_citations
                                 if cite.cited_paper_id == paper.paper_id and cite.citing_paper_id in doc_papers})
            for paper in state.representative_papers
        }
        cited_with_evidence = {
            cite.cited_paper_id
            for cite in state.candidate_citations
            if any(item.citation_id == cite.citation_id and item.verification_status == "verified"
                   for item in state.evidence)
        }
        cited_with_evidence.discard(None)
        enough_papers = report["totals"]["papers_with_verified_evidence"] >= min(
            2, len(state.representative_papers)
        )
        enough = report["status"] == "met" and enough_papers
        per_paper_cap = min(selection.fulltext_per_paper_cap, selection.fulltext_checks_per_paper)
        exhausted_citing = {
            gap.target_id
            for gap in state.gaps
            if gap.type == GapType.FULLTEXT_UNAVAILABLE and gap.status == GapStatus.EXHAUSTED and gap.target_id
        }
        # 与规则规划器的“低产出代表作”口径一致：连续 5 篇全文仍 0 证据，不再为它下载。
        low_yield = {
            paper.paper_id
            for paper in state.representative_papers
            if not self.config.agent.strict_llm and paper.paper_id not in cited_with_evidence and docs_per_paper.get(paper.paper_id, 0) >= 5
        }
        blocked = {c.citing_paper_id for c in state.candidate_citations
                   if docs_per_paper.get(c.cited_paper_id, 0) >= per_paper_cap}
        unattempted = [
            cite
            for cite in state.candidate_citations
            if cite.citing_paper_id not in doc_papers
            and cite.citing_paper_id not in exhausted_citing | blocked
            and cite.cited_paper_id not in low_yield
            and docs_per_paper.get(cite.cited_paper_id, 0) < per_paper_cap
        ]
        if self.config.agent.strict_llm and (state.pending_pairs() or any(not e.reason for e in state.evidence)):
            return True
        exhausted = report["status"] == "unreachable" or (not unattempted and not state.pending_pairs())
        return not (enough or exhausted)

    def _apply(self, state: ResearchState, decision: Decision, result: ToolResult) -> bool:
        """把工具观察合并进状态；返回是否产生集合增长/阶段变化。"""

        if not result.ok:
            return False
        data = result.data if isinstance(result.data, dict) else {}
        if decision.action == ActionName.FINISH.value and self._finish_blocked(state):
            self._last_observation = {
                "tool": "finish",
                "ok": True,
                "data": {
                    "no_op": True,
                    "message": (
                        "覆盖不足，暂不能结束：请继续 find_open_version 获取全文"
                        f"（目标：全文 ≥{self.config.run.selection.min_documents} 篇，"
                        f"每篇代表作 ≥{self.config.run.selection.min_documents_per_paper} 篇），"
                        "或 locate_citation 处理 pending_pairs；至少 2 篇代表作需要有正文证据。"
                        "只有候选引用都尝试完（全文不可得/达到上限）才会允许结束。"
                    ),
                },
            }
            return True
        if data.get("no_op"):
            # 工具幂等跳过（已下载/已定位/已分类）：模型已收到“无需重复”，不算无进展。
            return True
        if decision.action == ActionName.FINISH.value or data.get("finished"):
            state.finished = True
            state.stop_reason = str(
                data.get("reason") or decision.arguments.get("reason") or decision.reason or "finish"
            )
            return True

        before = state.fingerprint()
        for field_name, model, id_attr in _COLLECTIONS:
            if field_name in data:
                self._extend(getattr(state, field_name), data[field_name], model, id_attr)

        updated = self._apply_updates(state, data.get("updates") or [])
        revision = data.get("revision")
        if isinstance(revision, dict):
            from ..research.replanning import apply_revision

            summary = apply_revision(state, revision, self.config)
            data["revision_summary"] = summary
            updated = True

        next_stage = data.get("next_stage")
        if next_stage:
            stage = WorkflowStage(next_stage)
            if stage is WorkflowStage.FULLTEXT_ACQUISITION and state.documents and state.pending_pairs():
                # 已经有全文和待定位组合，不要再退回全文阶段（那里不允许 locate_citation）。
                pass
            else:
                state.stage = stage
        return updated or state.fingerprint() != before

    def _apply_updates(self, state: ResearchState, updates: list[Any]) -> bool:
        """按 data["updates"] 对既有实体做受控 patch；patch 必须通过原模型校验。"""

        models = {name: model for name, model, _ in _COLLECTIONS}
        id_fields = {name: id_attr for name, _, id_attr in _COLLECTIONS}
        applied = False
        for item in updates:
            if not isinstance(item, dict):
                continue
            collection = str(item.get("collection") or "")
            if collection not in models:
                continue
            model = models[collection]
            ident = str(item.get("id") or "")
            patch = item.get("patch") or {}
            if not isinstance(patch, dict) or not patch:
                continue
            id_attr = id_fields[collection]
            target = getattr(state, collection)
            for index, existing in enumerate(target):
                if getattr(existing, id_attr) != ident:
                    continue
                payload = {**existing.model_dump(mode="json"), **patch}
                target[index] = model.model_validate(payload)
                applied = True
                break
        return applied

    @staticmethod
    def _extend(target: list[Any], items: Any, model: type, id_attr: str) -> None:
        if not items:
            return
        existing = {getattr(item, id_attr) for item in target}
        # 缺口按 (type, target_id) 去重：同一个组合反复失败不应每次都生成新缺口，
        # 否则控制器会把“重复失败”误判为有进展，陷入死循环。
        gap_keys = {
            (getattr(item, "type", None), getattr(item, "target_id", None))
            for item in target
            if hasattr(item, "target_id")
        }
        for item in items:
            obj = item if isinstance(item, model) else model.model_validate(item)
            key = getattr(obj, id_attr)
            if key in existing:
                continue
            if hasattr(obj, "target_id"):
                gap_key = (getattr(obj, "type", None), obj.target_id)
                if gap_key in gap_keys:
                    continue
                gap_keys.add(gap_key)
            target.append(obj)
            existing.add(key)

    def _log(self, state: ResearchState, decision: Decision, result: ToolResult) -> None:
        if self.store is None:
            return
        self.store.append_jsonl("decision_log.jsonl", decision)
        self.store.append_jsonl(
            "tool_calls.jsonl",
            {
                "decision_id": decision.decision_id,
                "step": decision.step,
                "tool": decision.action,
                "arguments": decision.arguments,
                "ok": result.ok,
                "error": result.error,
                "result_id": decision.result_id,
                "data": result.data if decision.action == "find_open_version" else _trim_observation(result.data),
            },
        )


def _trim_observation(data: Any, *, budget: int = 4000) -> Any:
    """最近观察截断到可放进提示词的大小（JSON 字符串长度近似）。"""

    import json

    def _default(value: Any) -> Any:
        # 工具结果里可能带 pydantic 对象（如 Evidence）：转成可 JSON 的字段，而不是 repr 字符串。
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        return str(value)

    text = json.dumps(data, ensure_ascii=False, default=_default)
    if len(text) <= budget:
        return json.loads(text)
    if isinstance(data, dict) and "source_counts" in data:
        return {**data, "candidate_citations": data["candidate_citations"][:3], "truncated": True}
    return {"truncated": True, "preview": text[:budget]}
