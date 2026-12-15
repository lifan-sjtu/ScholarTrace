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
        self._reselected = False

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

        # 0) 身份核验阶段：证据里出现的高影响力作者逐个核验
        if state.get("stage") == "scholar_verification":
            verified = {item.get("author_id") for item in (context.get("verifications") or [])}
            pending = sorted(
                {
                    author_id
                    for item in evidence
                    for author_id in (item.get("notable_author_ids") or [])
                    if author_id not in verified
                }
            )
            if pending and "verify_scholar" in names:
                return _d(
                    "verify_scholar",
                    {"author_id": pending[0]},
                    "引用证据中出现高影响力作者候选，先核验其官方身份/头衔",
                )
            if "verify_scholar" not in names:
                return _d(
                    "finish",
                    {"reason": "身份核验阶段没有可用工具，停止并保留已有证据"},
                    "工具不可用",
                )

        # 0b) 低产出代表作换选：连续 5 篇全文仍 0 证据时，追加一篇新代表作。
        if (
            state.get("stage") == "citation_analysis"
            and not self._reselected
            and "select_papers" in names
            and authors
        ):
            low_yield = [
                item
                for item in papers
                if int(item.get("document_count") or 0) >= 5
                and int(item.get("evidence_count") or 0) == 0
            ]
            if low_yield:
                self._reselected = True
                return _d(
                    "select_papers",
                    {
                        "author_id": authors[0]["author_id"],
                        "exclude_paper_ids": [item["paper_id"] for item in papers],
                        "limit": 1,
                    },
                    f"代表作 {low_yield[0].get('title', '')[:40]} 已获取 5 篇全文仍无正文证据，"
                    "追加一篇新代表作，避免继续消耗预算",
                )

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
        # 4b) 全文（限制总文档数，按代表作轮询分配，避免第一篇吃光预算）
        per_paper_cap = min(
            self.config.run.selection.fulltext_per_paper_cap,
            self.config.run.selection.fulltext_checks_per_paper,
        )
        total_cap = max(self.config.run.selection.min_documents, per_paper_cap * len(papers))
        if (
            "find_open_version" in names
            and papers
            and len(documents) < total_cap
            and not context.get("pending_pairs")
        ):
            batch = self._pick_fulltext_batch(citations, documents, papers=papers, limit=3)
            if batch:
                args = {"paper_ids": batch} if len(batch) > 1 else {"paper_id": batch[0]}
                return _d("find_open_version", args, f"按代表作均衡获取候选引用全文（{len(batch)} 篇）")

        # 5) 定位引用（每篇代表作最多核查 fulltext_checks_per_paper 条引用）
        # 核查预算按“代表作 × 引用论文”去重，不能按 evidence 条数消耗：
        # 同一篇引用论文产生 3 条证据，只应消耗 1 次论文核查预算。
        cite_by_id = {cite["citation_id"]: cite for cite in citations}
        per_cited_papers: dict[str, set[str]] = {}
        for item in evidence:
            cite = cite_by_id.get(item.get("citation_id"))
            if cite is not None:
                per_cited_papers.setdefault(cite["cited_paper_id"], set()).add(cite["citing_paper_id"])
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
            exhausted_pairs = set(context.get("exhausted_pairs") or [])
            pairs: list[tuple[int, int, dict[str, Any], dict[str, Any]]] = []
            for doc_index, doc in enumerate(documents):
                if doc.get("parse_status") != "parsed":
                    continue
                for cite_index, cite in enumerate(citations):
                    if cite["citing_paper_id"] != doc["paper_id"]:
                        continue
                    if cite["citation_id"] in located:
                        continue
                    if (doc["document_id"], cite["cited_paper_id"]) in self._skip_pairs:
                        continue
                    if f"{doc['document_id']}|{cite['cited_paper_id']}" in exhausted_pairs:
                        continue
                    if len(per_cited_papers.get(cite["cited_paper_id"], set())) >= cap:
                        continue
                    pairs.append(
                        (
                            len(per_cited_papers.get(cite["cited_paper_id"], set())),
                            doc_index * 1000 + cite_index,
                            doc,
                            cite,
                        )
                    )
            if pairs:
                # 优先处理“已有证据最少”的代表作，保证三篇都被分析到
                _, _, doc, cite = min(pairs, key=lambda item: (item[0], item[1]))
                arguments = {"document_id": doc["document_id"], "paper_id": cite["cited_paper_id"]}
                if cite.get("reference_marker"):
                    arguments["reference_marker"] = cite["reference_marker"]
                return _d("locate_citation", arguments, "在正文中定位对代表作的引用句")

        # 6) 引用分类
        if "classify_citation" in names:
            for item in evidence:
                if not item.get("reason"):
                    return _d("classify_citation", {"evidence_id": item["evidence_id"]}, "按原文分类引用用途")

        # 7) 覆盖率不足时继续获取全文，避免过早 finish。
        #    至少要求 2 篇代表作有正文证据（代表作不足 2 篇时按实际篇数），
        #    否则会出现“只分析第一篇就结束”的假覆盖。
        cited_with_evidence = {
            next(
                (
                    cite["cited_paper_id"]
                    for cite in citations
                    if cite["citation_id"] == item.get("citation_id")
                ),
                None,
            )
            for item in evidence
        }
        cited_with_evidence.discard(None)
        need_more_papers = len(cited_with_evidence) < min(2, len(papers))
        selection = self.config.run.selection
        citing_to_cited = {cite["citing_paper_id"]: cite["cited_paper_id"] for cite in citations}
        docs_per_paper: dict[str, int] = {}
        for doc in documents:
            cited = citing_to_cited.get(doc.get("paper_id"))
            if cited:
                docs_per_paper[cited] = docs_per_paper.get(cited, 0) + 1
        every_paper_covered = all(
            docs_per_paper.get(paper.get("paper_id"), 0) >= selection.min_documents_per_paper
            for paper in papers
        )
        short = (
            len(documents) < selection.min_documents
            or len(evidence) < 8
            or need_more_papers
            or not every_paper_covered
        )
        if short and not context.get("pending_pairs"):
            if "find_open_version" in names:
                batch = self._pick_fulltext_batch(citations, documents, papers=papers, limit=3)
                if batch:
                    args = {"paper_ids": batch} if len(batch) > 1 else {"paper_id": batch[0]}
                    return _d(
                        "find_open_version",
                        args,
                        f"覆盖率不足（文档 {len(documents)}/{selection.min_documents}，证据 {len(evidence)}/8，"
                        f"有证据的代表作 {len(cited_with_evidence)}/{len(papers)}，"
                        f"每篇代表作至少 {selection.min_documents_per_paper} 篇全文），继续获取全文",
                    )

        # 收尾前必须把证据中出现的高影响力作者核验完，不能带着未核验身份结束
        if "verify_scholar" in names:
            verified = {item.get("author_id") for item in (context.get("verifications") or [])}
            pending = sorted(
                {
                    author_id
                    for item in evidence
                    for author_id in (item.get("notable_author_ids") or [])
                    if author_id not in verified
                }
            )
            if pending:
                return _d(
                    "verify_scholar",
                    {"author_id": pending[0]},
                    "结束前核验引用证据中出现的高影响力作者身份",
                )

        return _d(
            "finish",
            {"reason": "证据链已建立：文档与证据数达到最低覆盖要求，进入结论文档阶段"},
            "固定流程阶段完成",
        )

    def _pick_fulltext_batch(
        self,
        citations: list[dict[str, Any]],
        documents: list[dict[str, Any]],
        *,
        papers: list[dict[str, Any]] | None = None,
        limit: int = 3,
        exclude: set[str] | None = None,
    ) -> list[str]:
        """按被引代表作轮询挑选待下载的引用论文，保证每篇代表作都有机会获得全文。"""

        excluded = set(exclude or ())

        downloaded = {doc.get("paper_id") for doc in documents}
        citing_to_cited = {cite["citing_paper_id"]: cite["cited_paper_id"] for cite in citations}
        doc_counts: dict[str, int] = {}
        for doc in documents:
            cited = citing_to_cited.get(doc.get("paper_id"))
            if cited:
                doc_counts[cited] = doc_counts.get(cited, 0) + 1

        buckets: dict[str, list[str]] = {}
        for cite in citations:
            buckets.setdefault(cite["cited_paper_id"], []).append(cite["citing_paper_id"])

        batch: list[str] = []
        while len(batch) < limit:
            options: list[tuple[int, str, str]] = []
            per_paper_cap = min(
                self.config.run.selection.fulltext_per_paper_cap,
                self.config.run.selection.fulltext_checks_per_paper,
            )
            low_yield = {
                str(item.get("paper_id"))
                for item in (papers or [])
                if int(item.get("document_count") or 0) >= 5
                and int(item.get("evidence_count") or 0) == 0
            }
            for cited, citing_ids in buckets.items():
                if doc_counts.get(cited, 0) >= per_paper_cap:
                    continue
                # 连续 5 篇全文仍 0 证据：判定为低产出代表作，把预算让给其他论文。
                if cited in low_yield:
                    continue
                candidate = next(
                    (
                        pid
                        for pid in citing_ids
                        if pid not in downloaded
                        and pid not in batch
                        and pid not in self._skip_papers
                        and pid not in excluded
                    ),
                    None,
                )
                if candidate:
                    options.append((doc_counts.get(cited, 0), cited, candidate))
            if not options:
                break
            _, cited, candidate = min(options)
            batch.append(candidate)
            doc_counts[cited] = doc_counts.get(cited, 0) + 1
        return batch

    def _update_skip(self, action: str | None, args: dict[str, Any], data: dict[str, Any]) -> None:
        if action == "collect_citations" and not data.get("candidate_citations"):
            paper_id = str(args.get("paper_id") or "")
            if paper_id and data.get("remaining_papers"):
                # 该代表作在时间窗内没有可获取的引用：跳过，避免无限重试
                self._skip_papers.add(paper_id)
        if action == "find_open_version":
            # 一批里被跳过（已有全文/已标记缺口）或产生缺口的论文都要记住，
            # 否则下一批又会把它们选进来，150 条候选只会反复尝试同几篇。
            for paper_id in data.get("skipped") or []:
                self._skip_papers.add(str(paper_id))
            for gap in data.get("gaps") or []:
                if isinstance(gap, dict) and gap.get("target_id"):
                    self._skip_papers.add(str(gap["target_id"]))
            if not data.get("documents"):
                ids = args.get("paper_ids") or [args.get("paper_id")]
                for paper_id in ids:
                    if paper_id:
                        self._skip_papers.add(str(paper_id))
