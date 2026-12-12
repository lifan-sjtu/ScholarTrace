"""离线规则策略：没有 LLM 时也能端到端跑通“固定流程”基线。

它不是智能体：不做语义判断，只按阶段给出确定性的下一步，用来
（1）验证工具链与产物格式；（2）作为 TASK.md 要求的基线对照实现。
真正的自适应决策仍由 LLM 模式承担。
"""

from __future__ import annotations

from typing import Any

from ..config import Config


def _d(action: str, arguments: dict[str, Any], reason: str) -> dict[str, Any]:
    return {"action": action, "arguments": arguments, "reason": reason}


class HeuristicPolicy:
    supports_generation = False

    def __init__(self, config: Config) -> None:
        self.config = config
        self._skip_papers: set[str] = set()
        self._skip_citations: set[str] = set()
        self._skip_pairs: set[tuple[str, str]] = set()

    def decide(self, context: dict[str, Any], actions: list[dict[str, Any]]) -> dict[str, Any]:
        names = {item["name"] for item in actions}
        state = context.get("state") or {}
        counts = state.get("counts") or {}
        target = context.get("target") or {}
        authors = context.get("authors") or []
        papers = context.get("papers") or []
        documents = context.get("documents") or []
        citations = context.get("citations") or []
        evidence = context.get("evidence") or []
        obs = context.get("last_observation") or {}
        last = context.get("last_decision") or {}
        data = obs.get("data") or {}
        last_action = last.get("action")
        last_args = last.get("arguments") or {}

        self._update_skip(last_action, last_args, data)

        # 1) 作者消歧
        if counts.get("authors", 0) == 0:
            if "verify_author" in names and data.get("candidates"):
                candidates = [
                    item for item in data["candidates"] if item.get("author_id") not in self._skip_papers
                ]
                if candidates:
                    best = max(
                        candidates,
                        key=lambda item: (bool(item.get("institution_match")), item.get("name_score") or 0),
                    )
                    return _d(
                        "verify_author",
                        {"author_id": best["author_id"]},
                        f"候选 {best['name']} 的机构匹配={best['institution_match']}、姓名分={best['name_score']}",
                    )
            if "verify_author" in names and target.get("openalex_id"):
                return _d("verify_author", {"author_id": target["openalex_id"]}, "配置已提供 OpenAlex ID")
            if "search_author" in names:
                query = target.get("english_name") or target.get("name") or ""
                return _d("search_author", {"query": query}, "缺少作者 ID，先检索同名候选作者")

        # 2) 代表作
        if authors and counts.get("representative_papers", 0) == 0 and "select_papers" in names:
            return _d("select_papers", {"author_id": authors[0]["author_id"]}, "按被引降序选择代表作")

        # 3) 候选引用：仍有代表作没有任何候选引用时，逐篇补齐（不能只收第一篇）
        if papers and "collect_citations" in names:
            missing = [
                item
                for item in (context.get("papers_without_citations") or [])
                if item.get("paper_id") not in self._skip_papers
            ]
            if missing or counts.get("candidate_citations", 0) == 0:
                paper_id = missing[0]["paper_id"] if missing else None
                return _d(
                    "collect_citations",
                    {"paper_id": paper_id} if paper_id else {},
                    f"仍有代表作缺少候选引用（{len(missing)} 篇），按配置上限逐篇收集",
                )

        # 4) 已有证据先分类，避免定位/下载饥饿
        if "classify_citation" in names and last_action != "match_reference":
            for item in evidence:
                if not item.get("reason"):
                    return _d(
                        "classify_citation",
                        {"evidence_id": item["evidence_id"]},
                        "先分类已有证据，再继续下载/定位",
                    )
        # 4b) 全文（限制总文档数，避免无限下载）
        if "find_open_version" in names and papers and len(documents) < max(12, 6 * len(papers)):
            downloaded = {doc["paper_id"] for doc in documents}
            seen: set[str] = set()
            pending: list[str] = []
            for cite in citations:
                pid = cite["citing_paper_id"]
                if pid in downloaded or pid in seen or pid in self._skip_papers:
                    continue
                seen.add(pid)
                pending.append(pid)
            if pending:
                batch = pending[:3]
                args = {"paper_ids": batch} if len(batch) > 1 else {"paper_id": batch[0]}
                return _d("find_open_version", args, f"批量获取候选引用全文（{len(batch)} 篇）")

        # 5) 定位引用（每篇代表作最多核查 fulltext_checks_per_paper 条引用）
        per_cited: dict[str, int] = {}
        for item in evidence:
            for cite in citations:
                if cite["citation_id"] == item.get("citation_id"):
                    per_cited[cite["cited_paper_id"]] = per_cited.get(cite["cited_paper_id"], 0) + 1
                    break
        cap = self.config.run.selection.fulltext_checks_per_paper
        if "classify_citation" in names and last_action != "match_reference":
            for item in evidence:
                if not item.get("reason"):
                    return _d(
                        "classify_citation",
                        {"evidence_id": item["evidence_id"]},
                        "先分类已有证据，再继续定位新引用",
                    )
        if "locate_citation" in names:
            if last_action == "match_reference" and last_args:
                if data.get("match") and data["match"].get("marker"):
                    return _d(
                        "locate_citation",
                        {
                            "document_id": last_args["document_id"],
                            "paper_id": last_args.get("paper_id"),
                            "reference_marker": data["match"]["marker"],
                        },
                        f"用参考文献标记 {data['match']['marker']} 定位正文",
                    )
                # 参考文献也未匹配：跳过该 (文档, 被引论文) 对
                if last_args.get("document_id") and last_args.get("paper_id"):
                    self._skip_pairs.add((last_args["document_id"], last_args["paper_id"]))
            if last_action == "locate_citation" and last_args:
                if not data.get("evidence") and not data.get("quotes"):
                    if last_args.get("reference_marker"):
                        # 带标记仍失败：跳过该对，交给下一个候选
                        self._skip_pairs.add((last_args["document_id"], last_args.get("paper_id") or ""))
                    else:
                        return _d(
                            "match_reference",
                            {
                                "document_id": last_args["document_id"],
                                "paper_id": last_args.get("paper_id"),
                            },
                            "标题针未命中，改用参考文献条目匹配数字引用",
                        )
            located = {item["citation_id"] for item in evidence}
            for doc in documents:
                if doc.get("parse_status") != "parsed":
                    continue
                for cite in citations:
                    if cite["citing_paper_id"] != doc["paper_id"]:
                        continue
                    if cite["citation_id"] in located:
                        continue
                    if (doc["document_id"], cite["cited_paper_id"]) in self._skip_pairs:
                        continue
                    if per_cited.get(cite["cited_paper_id"], 0) >= cap:
                        continue
                    arguments = {"document_id": doc["document_id"], "paper_id": cite["cited_paper_id"]}
                    if cite.get("reference_marker"):
                        arguments["reference_marker"] = cite["reference_marker"]
                    return _d("locate_citation", arguments, "在正文中定位对代表作的引用句")

        # 6) 引用分类
        if "classify_citation" in names:
            for item in evidence:
                if not item.get("reason"):
                    return _d("classify_citation", {"evidence_id": item["evidence_id"]}, "按原文分类引用用途")

        # 7) 覆盖率不足时继续获取全文，避免过早 finish
        if len(documents) < 8 or len(evidence) < 8:
            if "find_open_version" in names:
                downloaded = {doc.get("paper_id") for doc in documents}
                batch: list[str] = []
                for cite in citations:
                    pid = cite.get("citing_paper_id")
                    if pid and pid not in downloaded and pid not in self._skip_papers:
                        batch.append(pid)
                    if len(batch) >= 3:
                        break
                if batch:
                    args = {"paper_ids": batch} if len(batch) > 1 else {"paper_id": batch[0]}
                    return _d(
                        "find_open_version",
                        args,
                        f"覆盖率不足（文档 {len(documents)}/8，证据 {len(evidence)}/8），继续获取全文",
                    )

        return _d(
            "finish",
            {"reason": "证据链已建立：文档与证据数达到最低覆盖要求，进入结论文档阶段"},
            "固定流程阶段完成",
        )

    def _update_skip(self, action: str | None, args: dict[str, Any], data: dict[str, Any]) -> None:
        if action == "collect_citations" and not data.get("candidate_citations"):
            paper_id = str(args.get("paper_id") or "")
            if paper_id and data.get("remaining_papers"):
                # 该代表作在时间窗内没有可获取的引用：跳过，避免无限重试
                self._skip_papers.add(paper_id)
        if action == "find_open_version" and not data.get("documents"):
            ids = args.get("paper_ids") or [args.get("paper_id")]
            for paper_id in ids:
                if paper_id:
                    self._skip_papers.add(str(paper_id))
