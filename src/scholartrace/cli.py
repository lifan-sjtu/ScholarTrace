"""ScholarTrace 命令行入口（TASK.md §11）。

子命令：
  research --config configs/wang_rui.yaml [--mode baseline] [--dry-run]
  resume   --run-id <run_id>
  authors  --config configs/wang_rui.yaml [--limit 3] [--author-id A5100431149]
  citations --run-id <run_id> [--limit 50]
  schemas  [--out <path>]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml
from pydantic import BaseModel

from . import schemas as schema_module
from .config import DEFAULT_CONFIG_PATH, Config, ConfigError, config_digest, load_config
from .core.budget import Budget
from .core.controller import Controller
from .core.state import ResearchState
from .llm.base import LLMConfigError
from .llm.client import from_env
from .llm.logged import LoggingLLM
from .llm.policy import HeuristicPolicy
from .pipeline import build_context, load_state
from .providers import HttpClient, OpenAlexClient, ProviderError, UnpaywallClient
from .providers.openalex import OPENALEX_BASE
from .reporting.report import render_report
from .research import AuthorResolutionError, collect_candidate_citations, discover_target
from .schemas import (
    Author,
    BudgetSnapshot,
    Citation,
    Decision,
    Document,
    Evidence,
    EvidenceGap,
    Paper,
    RunManifest,
    ScholarVerification,
    WorkflowStage,
)
from .storage.artifacts import RunStore
from .tools.builtin import default_registry


def build_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _git_commit() -> str | None:
    """读取仓库 HEAD；直接解析 .git，避免受限环境下创建子进程管道失败。"""

    root = Path(__file__).resolve().parents[2]
    git_dir = root / ".git"
    try:
        if git_dir.is_file():
            text = git_dir.read_text(encoding="utf-8").strip()
            if text.startswith("gitdir:"):
                git_dir = (root / text.split(":", 1)[1].strip()).resolve()
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            ref_file = git_dir / ref
            if ref_file.is_file():
                sha = ref_file.read_text(encoding="utf-8").strip()
                return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None
            packed = git_dir / "packed-refs"
            if packed.is_file():
                for line in packed.read_text(encoding="utf-8").splitlines():
                    parts = line.split()
                    if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40}", parts[0]):
                        return parts[0]
            return None
        return head if re.fullmatch(r"[0-9a-f]{40}", head) else None
    except OSError:
        return None


def write_input_yaml(path: Path, config: Config) -> None:
    payload = config.model_dump(mode="json", exclude={"source_path"})
    path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _citing_titles(store: RunStore) -> dict[str, str]:
    """从 citing_works.json 读取引用论文标题（用于报告中的可读名称）。"""

    path = store.run_dir / "citing_works.json"
    if not path.exists():
        return {}
    titles: dict[str, str] = {}
    for work in store.read_json("citing_works.json"):
        raw_id = work.get("paper_id") or work.get("id") or ""
        work_id = str(raw_id).replace("openalex:", "").rsplit("/", 1)[-1]
        if work_id:
            key = raw_id if raw_id.startswith("s2:") else f"openalex:{work_id}"
            titles[key] = work.get("title") or "未知文献"
    return titles


def _write_outputs(
    store: RunStore,
    state: ResearchState,
    manifest: RunManifest,
    selection=None,
    config=None,
) -> None:
    """把控制器状态完整落盘，并生成报告；供 agent 运行与 resume 共用。"""

    from .reporting.report import build_coverage, stop_reason_summary
    from .research.synthesis import ensure_claims, team_audit

    if not manifest.git_commit:
        manifest.git_commit = _git_commit()
    stop = state.stop_reason or ""
    if not state.authors or not state.representative_papers or not state.candidate_citations:
        manifest.status = "failed"
        state.stop_reason = f"insufficient_input: {stop or 'empty discovery'}"
    elif stop.startswith(("stagnation", "no_progress", "llm_error", "invalid_model_output")):
        manifest.status = "failed"
    elif stop.startswith("budget_exhausted"):
        manifest.status = "budget_exhausted"
    elif stop.startswith("provider_unavailable"):
        manifest.status = "provider_unavailable"
    elif not any(e.verification_status == "verified" for e in state.evidence) and manifest.status not in (
        "partial_completed",
        "coverage_infeasible",
        "provider_unavailable",
    ):
        manifest.status = "failed"
    state.stop_reason = stop_reason_summary(state, state.stop_reason)
    manifest.stop_reason = state.stop_reason
    ensure_claims(state, _citing_titles(store))
    store.write_json("authors.json", [item.model_dump(mode="json") for item in state.authors])
    store.write_json(
        "representative_papers.json", [item.model_dump(mode="json") for item in state.representative_papers]
    )
    store.write_json(
        "candidate_citations.json", [item.model_dump(mode="json") for item in state.candidate_citations]
    )
    store.write_json("documents.json", [item.model_dump(mode="json") for item in state.documents])
    store.write_json("evidence.json", [item.model_dump(mode="json") for item in state.evidence])
    _write_evidence_csv(store, state.evidence, state.candidate_citations)
    store.write_json(
        "scholar_verification.json", [item.model_dump(mode="json") for item in state.verifications]
    )
    store.write_json("gaps.json", [item.model_dump(mode="json") for item in state.gaps])
    store.write_json("claims.json", [item.model_dump(mode="json") for item in state.claims])
    # 重规划归档只增不删；单独落盘，报告与后续 resume 都能区分活跃/历史结果。
    store.write_json(
        "archived_papers.json", [item.model_dump(mode="json") for item in state.archived_papers]
    )
    store.write_json(
        "archived_citations.json", [item.model_dump(mode="json") for item in state.archived_citations]
    )
    store.write_json(
        "archived_documents.json", [item.model_dump(mode="json") for item in state.archived_documents]
    )
    store.write_json(
        "archived_evidence.json", [item.model_dump(mode="json") for item in state.archived_evidence]
    )
    store.write_json("revision_history.json", state.revision_history)
    store.write_json("rejected_replacements.json", state.rejected_replacements)
    coverage = build_coverage(state, selection)
    store.write_json("coverage.json", coverage.model_dump(mode="json"))
    store.write_json("team_audit.json", team_audit(state))
    scope = None
    if selection is not None and state.authors:
        author = state.authors[0]
        scope = {
            "目标学者": f"{author.name}（{author.author_id}）",
            "代表作数量": f"{len(state.representative_papers)}（配置上限 {selection.representative_papers}）",
            "每篇候选引用上限": selection.candidates_per_paper,
            "每篇全文核查上限": selection.fulltext_checks_per_paper,
            "候选排序策略": selection.candidate_strategy,
            "覆盖要求": f"全文合计≥{selection.min_documents}，每篇≥{selection.min_documents_per_paper}",
            "可行性预探测": "开启" if selection.feasibility.enabled else "关闭",
            "受控重规划": (
                f"开启（最多 {selection.replanning.max_revisions} 次）"
                if selection.replanning.enabled
                else "关闭"
            ),
            "规划模式": manifest.planning_mode or "未记录",
            "分类模式": (manifest.classification or {}).get("mode", "未记录"),
            "模型": manifest.model or "未记录",
        }
    if scope and config is not None:
        scope.update({
            "调查年份": f"{config.run.time_range.start_year}–{config.run.time_range.end_year}",
            "文献来源": "、".join(config.run.sources),
            "关注问题": config.target.research_direction or "综合调查",
            "调用上限": f"模型 {config.run.budget.max_llm_calls}，检索工具 {config.run.budget.max_search_calls}",
            "筛选偏好": {"balanced": "综合贡献与可核查性", "method": "方法和资源复用", "breadth": "方向多样性"}[
                selection.representative_rule],
        })
        if store.exists("selection_decision.json"):
            record = store.read_json("selection_decision.json")
            ranking = record.get("ranking")
            if ranking:
                w = ranking["weights"]
                scope["选篇权重"] = (f"被引量 {w['citations']} / 有效全文 {w['supply']} / "
                                 f"正文定位 {w['linked']} / 方法线索 {w['method']} / 方向 {w.get('direction', 0)}")
                if ranking["all_required"]:
                    scope["选篇限制"] = "入围篇数等于所需篇数，权重仅影响排序。"
            decision = record.get("decision", {})
            scope["模型选篇说明"] = decision.get("reason", "")
            for paper in state.representative_papers:
                detail = (decision.get("reasons") or {}).get(paper.paper_id)
                if detail:
                    scope[paper.title] = detail
    html = render_report(
        state,
        scope=scope,
        documents_by_id={document.document_id: document for document in state.documents},
        citations_by_id={citation.citation_id: citation for citation in state.candidate_citations},
        citing_titles=_citing_titles(store),
    )
    (store.run_dir / "research_report.html").write_text(html, encoding="utf-8")
    store.write_manifest(manifest)


def _read_jsonl(store: RunStore, name: str) -> list[dict]:
    """读取 JSONL 产物（每行一个对象）；文件不存在时返回空列表。"""

    path = store.run_dir / name
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _log_decision(store: RunStore, *, stage: WorkflowStage, action: str, reason: str,
                  arguments: dict | None = None, gap_id: str | None = None,
                  result_id: str | None = None) -> None:
    """把一次实际执行的动作写入 decision_log.jsonl，供报告与人工复盘。"""
    from .schemas import ActionName

    existing = _read_jsonl(store, "decision_log.jsonl")
    step = len(existing)
    store.append_jsonl(
        "decision_log.jsonl",
        Decision(
            decision_id=f"dec-{step:04d}",
            step=step,
            stage=stage,
            gap_id=gap_id,
            action=ActionName(action).value,
            arguments=arguments or {},
            reason=reason,
            result_id=result_id,
            budget_before=BudgetSnapshot(steps=step),
            budget_after=BudgetSnapshot(steps=step + 1),
        ).model_dump(mode="json"),
    )


def _apply_overrides(config: Config, args: argparse.Namespace) -> None:
    """命令行覆盖消融开关（S0/S1/S2 不必各写一份配置文件）。"""

    if getattr(args, "mode", None):
        config.run.mode = args.mode
    if getattr(args, "classification_mode", None):
        config.classification.mode = args.classification_mode
    if getattr(args, "planning_mode", None):
        config.agent.planning_mode = args.planning_mode


def _finish_research(store, state, manifest, controller):
    config = controller.config
    stop = getattr(state, "stop_reason", None) or ""
    manifest.status = "completed"
    if config.agent.strict_llm:
        missing = controller._coverage_deficits(state)
        report = controller._coverage_report(state) if hasattr(controller, "_coverage_report") else None
        required = config.run.selection.representative_papers
        representatives = getattr(state, "representative_papers", [])
        if not missing and len(representatives) >= required:
            manifest.status = "completed"
        elif stop.startswith("budget_exhausted"):
            manifest.status = "budget_exhausted"
        elif stop.startswith("provider_unavailable"):
            manifest.status = "provider_unavailable"
        elif report is not None and report["status"] == "unreachable":
            manifest.status = "coverage_infeasible"
        elif (
            report is not None
            and config.run.selection.replanning.allow_partial_completion
            and report["totals"]["evidence_verified"] > 0
        ):
            manifest.status = "partial_completed"
        else:
            manifest.status = "coverage_infeasible"
        if manifest.status != "completed":
            state.stop_reason = f"insufficient_coverage: {missing}; {stop}" if missing else stop
    manifest.stop_reason = getattr(state, "stop_reason", None)
    _write_outputs(store, state, manifest, getattr(config.run, "selection", None), config)


def run_research(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _apply_overrides(config, args)

    if getattr(args, "candidate_snapshot", None):
        config.agent.candidate_snapshot = args.candidate_snapshot
    if config.agent.strict_llm and (
        (args.policy or config.agent.planning_mode) != "llm" or config.classification.mode != "llm"
        or config.run.mode == "baseline" or args.from_run
    ):
        print("strict_llm 需要全新 LLM 规划和分类运行", file=sys.stderr)
        return 2
    run_id = args.run_id or build_run_id()
    store = RunStore(config.run.output_root, run_id)
    if any(store.run_dir.iterdir()):
        print(f"[ScholarTrace] 目录已有运行记录，请换用新 run_id 或 resume：{store.run_dir}", file=sys.stderr)
        return 2
    manifest = RunManifest(
        run_id=run_id,
        created_at=datetime.now().astimezone(),
        mode=config.run.mode,
        config_digest=config_digest(args.config),
        git_commit=_git_commit(),
        status="running",
    )
    store.write_manifest(manifest)
    write_input_yaml(store.run_dir / "input.yaml", config)

    context = build_context(config, store=store)
    registry = default_registry(context)

    if args.dry_run:
        for stage in WorkflowStage:
            names = [item["name"] for item in registry.schemas(stage)]
            print(f"[{stage.value}] {names}")
        context.close()
        manifest.status = "completed"
        manifest.stop_reason = "dry_run"
        store.write_manifest(manifest)
        print(f"[ScholarTrace] dry-run 完成：{store.run_dir}")
        return 0

    state = ResearchState(run_id=run_id, stage=WorkflowStage.AUTHOR_DISAMBIGUATION)
    if args.from_run:
        source = RunStore(config.run.output_root, args.from_run)
        loaded = load_state(source)
        if loaded is None:
            context.close()
            print(f"[ScholarTrace] 找不到可恢复的产物：{source.run_dir}", file=sys.stderr)
            return 2
        state = loaded.model_copy(update={"run_id": run_id, "decisions": [], "finished": False, "stop_reason": None})
        # 引用论文元数据不属于 Pydantic 集合，必须单独带到新 run，
        # 否则续跑时新定位的证据拿不到作者信息，无法触发身份核验。
        if source.exists("recall.json"):
            store.write_json("recall.json", source.read_json("recall.json"))
        if source.exists("citing_works.json"):
            works = source.read_json("citing_works.json") or []
            store.write_json("citing_works.json", works)
            for work in works:
                if isinstance(work, dict) and work.get("paper_id"):
                    context.works[str(work["paper_id"])] = work

    policy = args.policy or (
        "rule" if config.run.mode == "baseline" or config.agent.planning_mode == "rule" else "llm"
    )
    if policy == "rule":
        manifest.mode = "baseline"
    manifest.planning_mode = policy
    manifest.classification = config.classification.model_dump()
    manifest.model = config.llm.model
    manifest.dataset_version = config.evaluation.dataset_version
    store.write_manifest(manifest)
    try:
        if policy == "rule":
            llm = LoggingLLM(HeuristicPolicy(config), store)
        else:
            llm = LoggingLLM(from_env(settings=config.llm), store, cache=not config.agent.strict_llm)
            manifest.model = llm.inner.model
            store.write_manifest(manifest)
    except LLMConfigError as exc:
        context.close()
        print(f"[ScholarTrace] {exc}；可加 --policy rule 用离线规则基线运行", file=sys.stderr)
        manifest.status = "failed"
        manifest.stop_reason = str(exc)
        store.write_manifest(manifest)
        return 2

    context.llm = llm  # classify_citation 用同一模型判定用途/倾向（无生成能力时自动回退规则）
    # S1 消融：规则规划器 + LLM 分类器；规则策略不调用 LLM 规划。
    if policy == "rule" and config.classification.mode != "rule":
        try:
            context.llm = LoggingLLM(from_env(settings=config.llm), store)
        except LLMConfigError:
            context.llm = llm
    controller = Controller(config=config, registry=registry, llm=llm, store=store)
    controller.decision_source = "rule" if policy == "rule" else "llm"
    try:
        state = controller.run(state)
    finally:
        context.close()

    _finish_research(store, state, manifest, controller)
    print(f"[ScholarTrace] 运行 {run_id} {manifest.status}：{store.run_dir}（{state.stop_reason}）")
    return 2 if manifest.status == "failed" else 0


def resume_run(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    _apply_overrides(config, args)
    store = RunStore(config.run.output_root, args.run_id)
    checkpoint_path = store.run_dir / "checkpoint.json"
    if not checkpoint_path.exists():
        print(f"[ScholarTrace] 找不到 checkpoint：{checkpoint_path}", file=sys.stderr)
        return 2

    checkpoint = store.load_checkpoint()
    if store.exists("input.yaml"):
        original = load_config(store.run_dir / "input.yaml")
        if original.agent.strict_llm:
            config.agent.strict_llm = True
            config.agent.candidate_snapshot = original.agent.candidate_snapshot
    state = ResearchState.model_validate(checkpoint["state"])
    manifest_obj = RunManifest.model_validate(store.read_json("run_manifest.json"))
    previous_stop_reason = manifest_obj.stop_reason
    calls = _read_jsonl(store, "tool_calls.jsonl")
    if calls and calls[-1]["tool"] == "finish" and not calls[-1]["ok"]:
        # Older controllers incorrectly marked rejected finish calls as complete.
        manifest_obj.status = "failed"
        previous_stop_reason = "rejected_finish"
    if manifest_obj.status == "completed":
        context = build_context(config, store=store)
        try:
            _write_outputs(store, state, manifest_obj, config.run.selection, config)
        finally:
            context.close()
        print(f"[ScholarTrace] 运行 {args.run_id} 已完成（{manifest_obj.stop_reason or state.stop_reason or 'ok'}），已重新落盘报告")
        return 2 if manifest_obj.status == "failed" else 0
    state.finished = False
    state.previous_stop_reason = previous_stop_reason
    manifest_obj.previous_stop_reason = previous_stop_reason
    manifest_obj.resumed_from = args.run_id

    budget = Budget(config.run.budget)
    if checkpoint.get("budget"):
        budget.restore(BudgetSnapshot.model_validate(checkpoint["budget"]))

    # 恢复默认沿用原运行的规划方式（manifest），避免续跑时悄悄切换成 LLM 规划。
    policy = args.policy or manifest_obj.planning_mode or config.agent.planning_mode
    if config.agent.strict_llm and (policy != "llm" or config.classification.mode != "llm"):
        return 2
    manifest_obj.planning_mode = policy
    manifest_obj.classification = config.classification.model_dump()
    try:
        if policy == "rule":
            llm = LoggingLLM(HeuristicPolicy(config), store)
        else:
            llm = LoggingLLM(from_env(settings=config.llm), store, cache=not config.agent.strict_llm)
    except LLMConfigError as exc:
        print(f"[ScholarTrace] {exc}；可加 --policy rule 用离线规则基线继续", file=sys.stderr)
        return 2

    context = build_context(config, store=store)
    context.llm = llm
    if policy == "rule" and config.classification.mode != "rule":
        try:
            context.llm = LoggingLLM(from_env(settings=config.llm), store)
        except LLMConfigError:
            context.llm = llm
    registry = default_registry(context)
    controller = Controller(config=config, registry=registry, llm=llm, budget=budget, store=store)
    controller.decision_source = "rule" if policy == "rule" else "llm"
    try:
        state = controller.run(state)
    finally:
        context.close()

    _finish_research(store, state, manifest_obj, controller)
    print(f"[ScholarTrace] 恢复运行 {args.run_id} 结束：{state.stop_reason}")
    return 2 if manifest_obj.status == "failed" else 0


def dump_schemas(args: argparse.Namespace) -> int:
    models: dict[str, dict] = {}
    for name in schema_module.__all__:
        obj = getattr(schema_module, name)
        if isinstance(obj, type) and issubclass(obj, BaseModel):
            models[name] = obj.model_json_schema()
    payload = {
        "models": models,
        "tools": default_registry().schemas(None),
        "stages": [stage.value for stage in WorkflowStage],
    }
    out = Path(args.out) if args.out else Path("outputs/runs") / build_run_id() / "schemas.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ScholarTrace] schema 已导出：{out}")
    return 0


def run_authors(args: argparse.Namespace) -> int:
    """WP1：作者消歧 + 代表作选择，产物写入 outputs/runs/<run_id>/。"""
    config = load_config(args.config)
    try:
        report = discover_target(config, limit=args.limit, author_id=args.author_id)
    except AuthorResolutionError as exc:
        print(f"[ScholarTrace] 作者消歧失败：{exc}", file=sys.stderr)
        for candidate in exc.candidates[:10]:
            author = candidate.author
            affiliations = "；".join(author.affiliations[:2]) or "-"
            print(
                f"  {candidate.score:6.1f}  {author.author_id}  {author.name}  "
                f"{author.orcid or '-'}  {affiliations}",
                file=sys.stderr,
            )
        print(
            "[ScholarTrace] 可用 --author-id openalex:Axxxx 指定；或在配置中补充 target.orcid / research_direction",
            file=sys.stderr,
        )
        return 2
    except ProviderError as exc:
        print(f"[ScholarTrace] 数据源错误：{exc}", file=sys.stderr)
        return 2

    run_id = args.run_id or build_run_id()
    store = RunStore(config.run.output_root, run_id)
    store.write_json("authors.json", report.author)
    store.write_json(
        "author_candidates.json",
        [
            {
                "author": candidate.author.model_dump(mode="json"),
                "score": candidate.score,
                "reasons": list(candidate.reasons),
            }
            for candidate in report.candidates
        ],
    )
    store.write_json("representative_papers.json", [paper.model_dump(mode="json") for paper in report.papers])
    store.write_manifest(
        RunManifest(
            run_id=run_id,
            created_at=datetime.now().astimezone(),
            mode=config.run.mode,
            config_digest=config_digest(args.config),
            git_commit=_git_commit(),
            status="completed",
            stop_reason="author_discovery",
        )
    )

    _log_decision(
        store,
        stage=WorkflowStage.AUTHOR_DISAMBIGUATION,
        action="verify_author",
        reason=(
            f"同名候选 {len(report.candidates)} 个中选定 {report.author.author_id}（{report.author.name}），"
            f"依据机构/ORCID/代表作匹配；身份状态 {report.author.identity_status.value}"
        ),
        arguments={"author_id": report.author.author_id, "candidates": len(report.candidates)},
        result_id=report.author.author_id,
    )

    author = report.author
    print(
        f"[ScholarTrace] 目标作者：{author.name}（{author.author_id}），"
        f"身份状态：{author.identity_status.value}，外部请求 {report.requests} 次"
    )
    print(f"  机构：{'；'.join(author.affiliations[:3]) or '-'}")
    print(f"  ORCID：{author.orcid or '-'}")
    for note in report.notes:
        print(f"  备注：{note}")
    print(f"代表作（{len(report.papers)} 篇，按被引排序）：")
    for index, paper in enumerate(report.papers, start=1):
        doi = f"  doi:{paper.doi}" if paper.doi else ""
        print(f"  {index}. {paper.year}  {paper.citation_count or 0:>5} 引  {paper.title[:90]}{doi}")
    print(f"[ScholarTrace] 结果已写入：{store.run_dir}")
    return 0


def run_citations(args: argparse.Namespace) -> int:
    """WP2：为已选出的代表作收集候选引用。"""
    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    if not store.exists("representative_papers.json"):
        print(
            f"[ScholarTrace] 找不到代表作：{store.run_dir / 'representative_papers.json'}，请先运行 authors 子命令",
            file=sys.stderr,
        )
        return 2
    papers = [Paper.model_validate(item) for item in store.read_json("representative_papers.json")]

    counter = {"requests": 0}
    openalex = OpenAlexClient(
        HttpClient(
            base_url=OPENALEX_BASE,
            on_request=lambda: counter.__setitem__("requests", counter["requests"] + 1),
        )
    )
    context = build_context(config)
    try:
        batch = collect_candidate_citations(
            papers, config=config, openalex=openalex, per_paper_limit=args.limit,
            semantic_scholar=context.semantic_scholar if "semantic_scholar" in config.run.sources else None,
        )
    except ProviderError as exc:
        print(f"[ScholarTrace] 数据源错误：{exc}", file=sys.stderr)
        return 2
    finally:
        openalex.close()
        context.close()

    store.write_json("recall.json", batch.stats)
    store.write_json("candidate_citations.json", [item.model_dump(mode="json") for item in batch.citations])
    store.write_json("citing_works.json", batch.citing_works)
    store.write_json("citation_notes.json", {"notes": batch.notes, "per_paper": batch.per_paper})

    if store.exists("run_manifest.json"):
        manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
        manifest.status = "completed"
        manifest.stop_reason = "citations_collected"
        store.write_manifest(manifest)

    _log_decision(
        store,
        stage=WorkflowStage.CITATION_DISCOVERY,
        action="collect_citations",
        reason=f"按 {config.run.selection.candidate_strategy}、每篇上限 {args.limit or config.run.selection.candidates_per_paper} 收集候选引用，共 {len(batch.citations)} 条",
        arguments={"per_paper_limit": args.limit, "total": len(batch.citations)},
    )

    total_known = sum(paper.citation_count or 0 for paper in papers)
    print(
        f"[ScholarTrace] 候选引用：{len(batch.citations)} 条"
        f"（OpenAlex 请求 {counter['requests']} 次；代表作被引合计 {total_known}）"
    )
    for paper in papers:
        print(f"  {paper.title[:60]}：抽样 {batch.per_paper.get(paper.paper_id, 0)} / 被引 {paper.citation_count or 0}")
    ranked = sorted(batch.citing_works, key=lambda work: (work.get("citation_count") or 0), reverse=True)[:12]
    print("被引较高的候选引用论文：")
    for work in ranked:
        authors = "、".join(author["name"] for author in work["authors"][:3]) or "-"
        print(f"  {work['year']}  {work['citation_count'] or 0:>5} 引  {work['title'][:70]}  [{authors}]")
    print(f"[ScholarTrace] 结果已写入：{store.run_dir}")
    return 0


def _write_evidence_csv(store: RunStore, evidence: list, citations=None) -> None:
    import csv

    relations = {c.citation_id: c.team_relation for c in (citations or [])}
    with (store.run_dir / "evidence.csv").open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["evidence_id", "citation_id", "document_id", "page", "quote", "citation_types", "sentiment", "verification_status", "included", "reason", "team_relation", "adoption_verified"]
        )
        for item in evidence:
            writer.writerow(
                [
                    item.evidence_id,
                    item.citation_id,
                    item.document_id,
                    item.page,
                    item.quote,
                    ";".join(t.value for t in item.citation_types),
                    item.sentiment.value,
                    item.verification_status.value,
                    item.included,
                    item.reason or "",
                    relations.get(item.citation_id, "unknown"),
                    item.adoption_verified,
                ]
            )


def run_evidence(args: argparse.Namespace) -> int:
    """WP3：下载候选引用论文 PDF，抽取与代表作相关的原文句子（Evidence）。"""

    from .research.fulltext import (
        citation_needles,
        download_pdf,
        extract_pages,
        find_mentions,
        open_access_pdf,
    )
    from .schemas import Citation, Document, Evidence, ParseStatus, Sentiment, VerificationStatus

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    for name in ("representative_papers.json", "candidate_citations.json", "citing_works.json"):
        if not store.exists(name):
            print(f"[ScholarTrace] 缺少 {name}，请先运行 authors 与 citations 子命令", file=sys.stderr)
            return 2

    papers = {paper.paper_id: paper for paper in (Paper.model_validate(item) for item in store.read_json("representative_papers.json"))}
    citations = [Citation.model_validate(item) for item in store.read_json("candidate_citations.json")]
    works = {item["paper_id"]: item for item in store.read_json("citing_works.json")}

    targets = list(args.paper or [])
    if not targets:
        ranked = sorted(works.values(), key=lambda work: (work.get("citation_count") or 0), reverse=True)
        targets = [work["paper_id"] for work in ranked[:3]]

    workspace = store.run_dir.parents[2]
    pdf_dir = workspace / "data" / "pdfs"
    counter = {"requests": 0}
    openalex = OpenAlexClient(
        HttpClient(
            base_url=OPENALEX_BASE,
            on_request=lambda: counter.__setitem__("requests", counter["requests"] + 1),
        )
    )

    documents: list[Document] = []
    evidence: list[Evidence] = []
    notes: list[str] = []
    unpaywall = UnpaywallClient()
    try:
        for wid in targets:
            citing = works.get(wid)
            if citing is None:
                notes.append(f"{wid} 不在候选引用中，跳过")
                continue
            cited_ids = {c.cited_paper_id for c in citations if c.citing_paper_id == wid}
            needles: list[str] = []
            for pid in sorted(cited_ids):
                paper = papers.get(pid)
                if paper is None:
                    continue
                surname = None
                if paper.authors:
                    tokens = paper.authors[0].name.split()
                    surname = tokens[-1] if tokens else None
                needles.extend(citation_needles(paper.title, first_author_surname=surname, year=paper.year))
            try:
                work = citing if wid.startswith("s2:") else openalex.get_work(wid.removeprefix("openalex:"))
            except ProviderError as exc:
                notes.append(f"{citing['title'][:60]}：元数据获取失败 {exc}")
                continue
            urls: list[str] = []
            oa_url = open_access_pdf(work)
            if oa_url:
                urls.append(oa_url)
            doi = (work.get("doi") or "").replace("https://doi.org/", "").strip()
            if doi:
                try:
                    fallback = unpaywall.lookup_pdf(doi)
                    if fallback and fallback not in urls:
                        urls.append(fallback)
                except ProviderError as exc:
                    notes.append(f"{citing['title'][:60]}：Unpaywall 查询失败 {exc}")
            path = sha = None
            used_url = None
            last_pdf_error: ProviderError | None = None
            for candidate in urls:
                try:
                    path, sha = download_pdf(candidate, pdf_dir, filename=f"{wid.split(':', 1)[-1]}.pdf")
                    used_url = candidate
                    break
                except ProviderError as exc:
                    last_pdf_error = exc
            if path is None or sha is None or used_url is None:
                notes.append(f"{citing['title'][:60]}：PDF 获取失败（{last_pdf_error}）")
                continue
            try:
                pages = extract_pages(path)
            except ProviderError as exc:
                notes.append(f"{citing['title'][:60]}：PDF 解析失败 {exc}")
                continue

            doc_id = f"doc-{len(documents) + 1:04d}"
            documents.append(
                Document(
                    document_id=doc_id,
                    paper_id=wid,
                    version="v1",
                    url=used_url,
                    sha256=sha,
                    local_path=str(path.relative_to(workspace)),
                    parser="pymupdf",
                    parse_status=ParseStatus.PARSED,
                )
            )

            _log_decision(
                store,
                stage=WorkflowStage.FULLTEXT_ACQUISITION,
                action="find_open_version",
                reason=f"《{citing['title'][:60]}》优先 OA 位置、失败回退 Unpaywall",
                arguments={"paper_id": wid, "url": used_url},
                result_id=doc_id,
            )

            mentions_found = 0
            for pid in sorted(cited_ids):
                paper = papers.get(pid)
                if paper is None:
                    continue
                surname = paper.authors[0].name.split()[-1] if paper.authors else None
                local_needles = citation_needles(paper.title, first_author_surname=surname, year=paper.year)
                local_count = 0
                for mention in find_mentions(pages, local_needles, per_needle=2):
                    citation = next(c for c in citations if c.citing_paper_id == wid and c.cited_paper_id == pid)
                    evidence.append(
                        Evidence(
                            evidence_id=f"ev-{len(evidence) + 1:04d}",
                            citation_id=citation.citation_id,
                            document_id=doc_id,
                            quote=mention.quote,
                            page=mention.page,
                            offsets=(mention.start, mention.end),
                            citation_types=[],
                            sentiment=Sentiment.UNKNOWN,
                            verification_status=VerificationStatus.NOT_CHECKED,
                            included=False,
                            reason="仅抽取原文句，尚未分类与核验（WP4/WP5）",
                        )
                    )
                    local_count += 1
                mentions_found += local_count
                if not local_count:
                    notes.append(f"{citing['title'][:60]}：正文中未命中「{paper.title[:50]}」")
            print(
                f"[ScholarTrace] {citing['title'][:60]} → {len(pages)} 页，"
                f"抽到 {mentions_found} 条句子证据"
            )

            _log_decision(
                store,
                stage=WorkflowStage.CITATION_ANALYSIS,
                action="locate_citation",
                reason=f"《{citing['title'][:60]}》定位到 {mentions_found} 条引用句（{len(needles)} 个标题/作者变体）",
                arguments={"paper_id": wid, "mentions": mentions_found},
                result_id=doc_id,
            )
    finally:
        openalex.close()
        unpaywall.close()

    store.write_json("documents.json", [doc.model_dump(mode="json") for doc in documents])
    store.write_json("evidence.json", [item.model_dump(mode="json") for item in evidence])
    store.write_json("evidence_notes.json", {"notes": notes})
    _write_evidence_csv(store, evidence, citations)

    if store.exists("run_manifest.json"):
        manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
        manifest.status = "completed"
        manifest.stop_reason = "evidence_extracted"
        store.write_manifest(manifest)

    print(
        f"[ScholarTrace] 全文 {len(documents)} 篇、句子证据 {len(evidence)} 条"
        f"（OpenAlex 请求 {counter['requests']} 次）"
    )
    for note in notes:
        print(f"  注：{note}")
    for item in evidence[:8]:
        print(f"  {item.evidence_id} 第 {item.page} 页：{item.quote[:100]}")
    print(f"[ScholarTrace] 结果已写入：{store.run_dir}")
    return 0


def run_classify(args: argparse.Namespace) -> int:
    """WP4：对已抽取的句子证据做引用用途/倾向分类（规则版）。"""
    from .research.classify import classify_quote
    from .research.guards import apply_guards
    from .schemas import Evidence, VerificationStatus

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    if not store.exists("evidence.json"):
        print("[ScholarTrace] 缺少 evidence.json，请先运行 evidence 子命令", file=sys.stderr)
        return 2
    evidence = [Evidence.model_validate(item) for item in store.read_json("evidence.json")]
    if not evidence:
        print("[ScholarTrace] evidence.json 为空，无可分类内容", file=sys.stderr)
        return 2

    by_type: dict[str, int] = {}
    by_sentiment: dict[str, int] = {}
    citations = [Citation.model_validate(c) for c in store.read_json("candidate_citations.json")] if store.exists("candidate_citations.json") else []
    papers = {p["paper_id"]: p["title"] for p in store.read_json("representative_papers.json")} if store.exists("representative_papers.json") else {}
    titles = {c.citation_id: papers.get(c.cited_paper_id, "") for c in citations}
    for item in evidence:
        types, sentiment, reason = classify_quote(item.quote or "")
        outcome = apply_guards(
            item.quote or "", types, sentiment, reason, section=item.section,
            target_title=titles.get(item.citation_id, ""),
            verified=item.verification_status == VerificationStatus.VERIFIED,
        )
        item.citation_types = types
        item.sentiment = sentiment = outcome.sentiment
        item.included = outcome.included
        item.adoption_verified = outcome.adopted and outcome.included
        item.reason = outcome.reason
        for citation_type in types:
            by_type[citation_type.value] = by_type.get(citation_type.value, 0) + 1
        by_sentiment[sentiment.value] = by_sentiment.get(sentiment.value, 0) + 1

    store.write_json("evidence.json", [item.model_dump(mode="json") for item in evidence])
    _write_evidence_csv(store, evidence, citations)
    summary = {
        "total": len(evidence),
        "included": sum(1 for item in evidence if item.included),
        "by_type": by_type,
        "by_sentiment": by_sentiment,
    }
    store.write_json("evidence_classification.json", summary)
    _log_decision(
        store,
        stage=WorkflowStage.CITATION_ANALYSIS,
        action="classify_citation",
        reason=f"规则分类 {summary['total']} 条证据，纳入正向 {summary['included']} 条",
        arguments={"total": summary["total"], "included": summary["included"]},
    )

    if store.exists("run_manifest.json"):
        manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
        manifest.status = "completed"
        manifest.stop_reason = "evidence_classified"
        store.write_manifest(manifest)

    print(f"[ScholarTrace] 分类完成：{summary['total']} 条证据，纳入正向结论 {summary['included']} 条")
    print(f"  用途分布：{by_type}")
    print(f"  倾向分布：{by_sentiment}")
    for item in evidence:
        types = ",".join(t.value for t in item.citation_types)
        print(f"  {item.evidence_id} [{types} | {item.sentiment.value}] {item.quote[:80]}")
    print(f"[ScholarTrace] 结果已写入：{store.run_dir}")
    return 0


def run_verify(args: argparse.Namespace) -> int:
    """WP5：从官方页面核验学者身份/头衔，保存原文摘录。"""
    from .research.identity import verify_scholar

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    try:
        record = verify_scholar(args.name, args.org, args.url, author_id=args.author_id)
    except ProviderError as exc:
        print(f"[ScholarTrace] 页面获取失败：{exc}", file=sys.stderr)
        return 2

    records: list[ScholarVerification] = []
    if store.exists("scholar_verification.json"):
        records = [ScholarVerification.model_validate(item) for item in store.read_json("scholar_verification.json")]
    records = [item for item in records if item.author_id != record.author_id] + [record]
    store.write_json("scholar_verification.json", [item.model_dump(mode="json") for item in records])

    if store.exists("run_manifest.json"):
        manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
        manifest.status = "completed"
        manifest.stop_reason = "scholar_verified"
        store.write_manifest(manifest)

    _log_decision(
        store,
        stage=WorkflowStage.SCHOLAR_VERIFICATION,
        action="verify_scholar",
        reason=args.reason or f"核验引用者 {args.name} 的身份/头衔，来源 {args.url}",
        arguments={"author_id": args.author_id, "url": args.url},
        result_id=args.author_id,
    )

    print(f"[ScholarTrace] 身份核验：{args.name}（{args.author_id}）→ {record.status.value}")
    if record.title_or_award:
        print(f"  头衔/荣誉：{record.title_or_award}")
    print(f"  官方页面：{record.official_url}")
    print(f"  原文摘录：{record.source_excerpt[:180] if record.source_excerpt else '（未找到明确头衔）'}")
    print(f"[ScholarTrace] 结果已写入：{store.run_dir}")
    return 0


def run_dashboard(args: argparse.Namespace) -> int:
    """生成单文件运行概览页（纯静态 HTML，无外部依赖）。"""
    from .reporting.dashboard import render_dashboard

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    if not store.run_dir.exists():
        print(f"[ScholarTrace] 运行不存在：{store.run_dir}")
        return 2
    path = render_dashboard(store)
    print(f"[ScholarTrace] 可视化页面：{path}")
    return 0


def run_serve(args: argparse.Namespace) -> int:
    """启动本地交互式看板服务（运行列表 + 证据看板）。"""
    from .reporting.server import serve

    config = load_config(args.config)
    try:
        serve(config.run.output_root, host=args.host, port=args.port)
    except OSError as exc:
        print(f"[ScholarTrace] 启动失败：{exc}")
        return 2
    return 0


def run_report(args: argparse.Namespace) -> int:
    """WP6：从运行产物重建状态，生成中文 HTML 报告 + claims/coverage。"""
    from .core.state import ResearchState
    from .reporting.report import build_coverage
    from .research.synthesis import build_claims, claim_problems

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)

    def load(name: str, model):
        if not store.exists(name):
            return []
        payload = store.read_json(name)
        if isinstance(payload, dict):  # authors.json 是单条作者对象
            payload = [payload]
        return [model.model_validate(item) for item in payload]

    authors = load("authors.json", Author)
    papers = load("representative_papers.json", Paper)
    citations = load("candidate_citations.json", Citation)
    documents = load("documents.json", Document)
    evidence = load("evidence.json", Evidence)
    verifications = load("scholar_verification.json", ScholarVerification)
    gaps = load("gaps.json", EvidenceGap)

    # 空研究结果不能被标记为成功完成。作者核验可能成功，但代表作筛选
    # 失败或没有返回结果时，继续生成报告会制造“完成但无证据”的假象。
    if not authors or not papers:
        if store.exists("run_manifest.json"):
            manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
            manifest.status = "failed"
            manifest.stop_reason = "insufficient_input:no_author_or_representative_papers"
            store.write_manifest(manifest)
        print("[ScholarTrace] 无法生成有效报告：缺少作者或代表作结果。", file=sys.stderr)
        return 2

    scope = {
        "模式": config.run.mode,
        "时间范围": f"{config.run.time_range.start_year}–{config.run.time_range.end_year}",
        "数据来源": "、".join(config.run.sources),
        "代表作数": config.run.selection.representative_papers,
        "每篇候选上限": config.run.selection.candidates_per_paper,
        "每篇全文核查上限": config.run.selection.fulltext_checks_per_paper,
    }

    state = ResearchState(
        run_id=args.run_id,
        stage=WorkflowStage.REPORTING,
        authors=authors,
        representative_papers=papers,
        candidate_citations=citations,
        documents=documents,
        evidence=evidence,
        verifications=verifications,
        gaps=gaps,
        finished=True,
        stop_reason=store.read_json("run_manifest.json").get("stop_reason") if store.exists("run_manifest.json") else None,
    )
    citing_titles = _citing_titles(store)
    state.claims = build_claims(state, citing_titles)
    problems = claim_problems(state.claims, state.evidence)
    if problems:
        print("[ScholarTrace] 结论引用校验发现问题：")
        for problem in problems:
            print(f"  - {problem}")
    coverage = build_coverage(state)

    _log_decision(
        store,
        stage=WorkflowStage.REPORTING,
        action="finish",
        reason=f"生成报告：{len(state.claims)} 条结论，覆盖率按实际计数写入 coverage.json",
        arguments={"claims": len(state.claims)},
    )
    state.decisions = [Decision.model_validate(item) for item in _read_jsonl(store, "decision_log.jsonl")]

    from .research.synthesis import team_audit

    store.write_json("team_audit.json", team_audit(state))
    html = render_report(
        state,
        scope=scope,
        documents_by_id={document.document_id: document for document in documents},
        citations_by_id={citation.citation_id: citation for citation in citations},
        citing_titles=citing_titles,
    )
    (store.run_dir / "research_report.html").write_text(html, encoding="utf-8")
    _write_evidence_csv(store, evidence, citations)
    store.write_json("claims.json", [claim.model_dump(mode="json") for claim in state.claims])
    store.write_json("coverage.json", coverage.model_dump(mode="json"))

    print(f"[ScholarTrace] 报告已生成：{store.run_dir / 'research_report.html'}")
    print(f"  结论 {len(state.claims)} 条；决策记录 {len(state.decisions)} 条；覆盖率指标：")
    for name, value in coverage.metrics.items():
        print(f"    {name}: {'—' if value is None else value}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="scholartrace", description="证据驱动的学术影响力分析智能体")
    sub = parser.add_subparsers(dest="command", required=True)

    research = sub.add_parser("research", help="运行一次调研")
    research.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    research.add_argument("--mode", choices=["full", "baseline"])
    research.add_argument("--run-id", default=None)
    research.add_argument("--candidate-snapshot", help="复用指定 run 的候选元数据和 PDF 地址")
    research.add_argument("--dry-run", action="store_true", help="只打印各阶段可用工具，不调用模型")
    research.add_argument(
        "--from-run",
        default=None,
        help="从既有运行目录的产物继续（复制为新的 run_id），例如 wp1-wangrui",
    )
    research.add_argument(
        "--classification-mode",
        choices=["rule", "llm", "hybrid"],
        default=None,
        help="覆盖 classification.mode（S0 用 rule，S1/S2 用 hybrid）",
    )
    research.add_argument(
        "--planning-mode",
        choices=["rule", "llm"],
        default=None,
        help="覆盖 agent.planning_mode（默认按配置文件）",
    )
    research.add_argument(
        "--policy",
        choices=["llm", "rule"],
        default=None,
        help="llm=真实模型（默认）；rule=离线规则基线（等价 --mode baseline）",
    )
    research.set_defaults(func=run_research)

    resume = sub.add_parser("resume", help="从 checkpoint 恢复运行")
    resume.add_argument("--run-id", required=True)
    resume.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    resume.add_argument("--policy", choices=["llm", "rule"], default=None, help="恢复时使用的决策策略（默认沿用原运行）")
    resume.add_argument("--classification-mode", choices=["rule", "llm", "hybrid"], default=None)
    resume.add_argument("--planning-mode", choices=["rule", "llm"], default=None)
    resume.set_defaults(func=resume_run)

    authors = sub.add_parser("authors", help="作者消歧并选出代表作（WP1）")
    authors.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    authors.add_argument("--run-id", default=None)
    authors.add_argument("--limit", type=int, default=None, help="代表作数量，默认取运行配置")
    authors.add_argument("--author-id", default=None, help="人工指定 OpenAlex 作者 ID，如 A5100431149")
    authors.set_defaults(func=run_authors)

    citations = sub.add_parser("citations", help="收集代表作的候选引用（WP2）")
    citations.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    citations.add_argument("--run-id", required=True)
    citations.add_argument("--limit", type=int, default=None, help="每篇代表作的抽样上限，默认取运行配置")
    citations.set_defaults(func=run_citations)

    evidence = sub.add_parser("evidence", help="下载候选引用论文全文并抽取句子证据（WP3）")
    evidence.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    evidence.add_argument("--run-id", required=True)
    evidence.add_argument(
        "--paper",
        action="append",
        default=None,
        help="候选引用的 paper_id（openalex:W...），可重复；缺省时取被引最高的 3 篇",
    )
    evidence.set_defaults(func=run_evidence)

    classify = sub.add_parser("classify", help="对句子证据做引用用途/倾向分类（WP4）")
    classify.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    classify.add_argument("--run-id", required=True)
    classify.set_defaults(func=run_classify)

    verify = sub.add_parser("verify", help="从官方页面核验学者身份（WP5）")
    verify.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    verify.add_argument("--run-id", required=True)
    verify.add_argument("--author-id", required=True, help="例如 openalex:A5xxxx")
    verify.add_argument("--name", required=True)
    verify.add_argument("--org", default=None)
    verify.add_argument("--url", required=True, help="官方个人主页/机构页 URL")
    verify.add_argument("--reason", default=None, help="触发身份核验的证据依据（写入决策日志）")
    verify.set_defaults(func=run_verify)

    report = sub.add_parser("report", help="生成中文 HTML 报告（WP6）")
    report.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    report.add_argument("--run-id", required=True)
    report.set_defaults(func=run_report)

    dashboard_parser = sub.add_parser("dashboard", help="生成单文件运行概览页（加分项可视化）")
    dashboard_parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    dashboard_parser.add_argument("--run-id", required=True)
    dashboard_parser.set_defaults(func=run_dashboard)

    serve_parser = sub.add_parser("serve", help="启动本地交互式看板（浏览器里点选运行与证据）")
    serve_parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8787)
    serve_parser.set_defaults(func=run_serve)

    schemas_parser = sub.add_parser("schemas", help="导出数据契约与工具 schema")
    schemas_parser.add_argument("--out", default=None)
    schemas_parser.set_defaults(func=dump_schemas)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"[ScholarTrace] 配置错误：{exc}", file=sys.stderr)
        return 2
    except LLMConfigError as exc:
        print(f"[ScholarTrace] 模型配置错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
