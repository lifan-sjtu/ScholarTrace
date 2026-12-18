"""Claim 合成：把已核验证据组织成“可回查”的中文结论。

设计原则（TASK.md §9 / 课程指导）：
- 只使用 ``verification_status == verified`` 的证据；
- 每条结论都带 evidence_ids，报告里可以逐条点回原文；
- 没有证据的代表作只写“本次未定位到可核验证据”，不能写成“没有影响”；
- 文本只陈述计数与证据原话，不替作者下“重要/有影响力”的整体判断。

本模块是确定性的（不调用模型），因此同一份 evidence.json 总能得到同一组
claims；模型通过 ``add_claim`` 工具补充的结论保留在 state.claims 中，不会被
覆盖。
"""

from __future__ import annotations

from collections import Counter

from ..core.state import ResearchState
from ..schemas import Claim, Evidence, Sentiment, VerificationStatus

# 被视为“采用/复用/扩展”的引用用途（用于区分“背景提及”）
ADOPTIVE_TYPES = {
    "method_adoption",
    "method_extension",
    "dataset_reuse",
    "code_reuse",
}

MAX_QUOTE = 180


def _verified(evidence: list[Evidence]) -> list[Evidence]:
    return [item for item in evidence if item.verification_status is VerificationStatus.VERIFIED]


def _citing_label(state: ResearchState, evidence: Evidence, titles: dict[str, str]) -> str:
    for cite in state.candidate_citations:
        if cite.citation_id == evidence.citation_id:
            title = titles.get(cite.citing_paper_id)
            if title:
                return f"《{title}》"
            return cite.citing_paper_id
    return "未知引用文献"


def build_claims(
    state: ResearchState,
    citing_titles: dict[str, str] | None = None,
) -> list[Claim]:
    """生成确定性结论列表（编号 claim-0001 起，顺序稳定）。"""

    titles = citing_titles or {}
    claims: list[Claim] = []
    verified = _verified(state.evidence)

    def add(text: str, evidence_ids: list[str], status: VerificationStatus, *, summary: bool = False) -> None:
        claims.append(
            Claim(
                claim_id=f"claim-{len(claims) + 1:04d}",
                text=text,
                evidence_ids=list(dict.fromkeys(evidence_ids)),
                verification_status=status,
                is_coverage_summary=summary,
            )
        )

    # 1) 运行规模：只挂已核验证据，避免“结论引用了未核验证据”
    add(
        (
            f"本次运行以 {len(state.representative_papers)} 篇代表性论文为起点，"
            f"收集候选引用 {len(state.candidate_citations)} 条，获取全文 {len(state.documents)} 篇，"
            f"定位正文证据 {len(state.evidence)} 条（其中已核验 {len(verified)} 条）；"
            "未获取全文或未定位到原文的引用不纳入结论。"
        ),
        [item.evidence_id for item in verified],
        VerificationStatus.VERIFIED if verified else VerificationStatus.NOT_CHECKED,
        summary=True,
    )

    cites = {cite.citation_id: cite for cite in state.candidate_citations}

    # 2) 每篇代表作一条汇总结论
    for paper in state.representative_papers:
        paper_evidence = [
            item
            for item in verified
            if (cite := cites.get(item.citation_id)) is not None and cite.cited_paper_id == paper.paper_id
        ]
        if not paper_evidence:
            add(
                (
                    f"代表作《{paper.title}》（{paper.year or '年份未知'}）本次未定位到可核验的正文引用证据，"
                    "因此不对其后续影响下结论（未发现不等于不存在）。"
                ),
                [],
                VerificationStatus.NOT_CHECKED,
            )
            continue
        type_counts = Counter(ctype.value for item in paper_evidence for ctype in item.citation_types)
        adoptive = sum(
            1 for item in paper_evidence if any(ctype.value in ADOPTIVE_TYPES for ctype in item.citation_types)
        )
        included = [item for item in paper_evidence if item.included]
        included_adoptive = sum(item.adoption_verified for item in included)
        positive = sum(
            1 for item in included if item.sentiment is Sentiment.POSITIVE
            and item.evaluation_kind in {"citer_evaluative", "comparison_positive"}
        )
        positive_citer = sum(
            1 for item in included if item.evaluation_kind == "citer_evaluative"
        )
        positive_comparison = sum(
            1 for item in included if item.evaluation_kind == "comparison_positive"
        )
        positive_reported = sum(
            1 for item in included if item.evaluation_kind == "reported_result"
        )
        distribution = "、".join(f"{name}×{count}" for name, count in type_counts.most_common())
        positive_detail = (
            f"（引用论文评价 {positive_citer}、比较优势 {positive_comparison}、"
            f"转述代表作结果 {positive_reported}）"
            if positive
            else ""
        )
        add(
            (
                f"代表作《{paper.title}》（{paper.year or '年份未知'}）在已核验全文中共有 "
                f"{len(paper_evidence)} 条引用证据：分类为方法采用/扩展/复用 {adoptive} 条"
                f"（其中确认指向本代表作并纳入 {included_adoptive} 条）、明确正面评价 {positive} 条"
                f"{positive_detail}，共 {len(included)} 条纳入实质性正向影响；引用用途分布：{distribution}。"
            ),
            [item.evidence_id for item in paper_evidence],
            VerificationStatus.VERIFIED,
            summary=True,
        )

    relations = {c.citation_id: c.team_relation for c in state.candidate_citations}
    # 3) 每条“纳入正向结论”的证据单独成句，便于逐句回查
    for item in verified:
        if not item.included:
            continue
        types = "、".join(ctype.value for ctype in item.citation_types) or "用途未知"
        if not item.adoption_verified and any(t.value in ADOPTIVE_TYPES for t in item.citation_types):
            types = "评价（采用关系未确认）"
        relation = TEAM_LABELS[relations.get(item.citation_id, "unknown")]
        quote = item.quote.strip().replace("\n", " ")
        if len(quote) > MAX_QUOTE:
            quote = quote[:MAX_QUOTE] + "…"
        location = f"第 {item.page} 页" if item.page else "位置未知"
        add(
            (
                f"{_citing_label(state, item, titles)}（{relation}）在正文（{location}）以「{types}」方式引用代表作："
                f"『{quote}』"
            ),
            [item.evidence_id],
            VerificationStatus.VERIFIED,
        )

    # 4) 身份核验结论：只有“身份已核验 + 引用证据达到实质性正向标准”
    #    才写成“知名学者参与的实质性引用”；否则只陈述核验结果，不拔高。
    for record in state.verifications:
        related = [item for item in verified if record.author_id in item.notable_author_ids]
        supporting = [item for item in related if item.included]
        related_ids = [item.evidence_id for item in related]
        supporting_ids = [item.evidence_id for item in supporting]
        tail = (
            f"；对应证据：{'、'.join(supporting_ids)}。"
            if supporting_ids
            else "；其引用证据未达到实质性正向标准，不作为“知名学者正向引用”依据。"
        )
        if record.status is VerificationStatus.VERIFIED:
            if supporting:
                add(
                    (
                        f"引用者 {record.author_id} 的身份已核验：{record.title_or_award or '（未提取到头衔）'}"
                        f"（{record.organization or '机构未知'}），来源：{record.official_url}；"
                        "其参与的后续论文以方法采用/扩展/复用或明确正面评价方式引用代表作"
                        f"{tail}"
                    ),
                    supporting_ids,
                    VerificationStatus.VERIFIED,
                )
            else:
                add(
                    (
                        f"引用者 {record.author_id} 的身份已核验：{record.title_or_award or '（未提取到头衔）'}"
                        f"（{record.organization or '机构未知'}），来源：{record.official_url}；"
                        "但本次未找到其参与的、达到实质性正向标准的引用证据，故不计为知名学者正向引用。"
                    ),
                    related_ids,
                    VerificationStatus.INSUFFICIENT,
                )
        else:
            add(
                (
                    f"引用者 {record.author_id} 的身份未能核验（{record.organization or '机构未知'}），"
                    f"本次不作为“知名学者”依据{tail}"
                ),
                related_ids,
                VerificationStatus.INSUFFICIENT,
            )

    return claims


def claim_problems(claims: list[Claim], evidence: list[Evidence]) -> list[str]:
    """校验结论引用的证据是否存在、是否已核验、是否真正支持结论。

    规则：
    - 引用不存在的 evidence_id：错误；
    - 引用未核验证据：错误；
    - 有证据编号但没有任何一条被纳入：提示“证据不足”；
    - 结论标记 verified 却没有证据编号：错误。
    语义层面的“比较被误判为采用”仍需人工复核，这里只做结构化拦截。
    """

    by_id = {item.evidence_id: item for item in evidence}
    problems: list[str] = []
    for claim in claims:
        missing = [evidence_id for evidence_id in claim.evidence_ids if evidence_id not in by_id]
        if missing:
            problems.append(f"{claim.claim_id} 引用了不存在的证据：{', '.join(missing)}")
            continue
        unverified = [
            evidence_id
            for evidence_id in claim.evidence_ids
            if by_id[evidence_id].verification_status is not VerificationStatus.VERIFIED
        ]
        if unverified:
            problems.append(f"{claim.claim_id} 引用了未核验证据：{', '.join(unverified)}")
        # INSUFFICIENT 结论可以合法引用已核验但被过滤的证据，用来说明
        # “身份已核验但没有达到正向标准”。普通待核验/正向结论仍需
        # 至少有一条 included 证据支持。
        if (
            claim.verification_status is not VerificationStatus.INSUFFICIENT
            and not (claim.source == "auto" and claim.is_coverage_summary)
            and claim.evidence_ids
            and not any(by_id[item].included for item in claim.evidence_ids)
        ):
            problems.append(f"{claim.claim_id} 的证据均未纳入正向结论，结论缺乏有效支持")
        if claim.verification_status is VerificationStatus.VERIFIED and not claim.evidence_ids:
            problems.append(f"{claim.claim_id} 标记为 verified 但没有证据编号")
    return problems


def ensure_claims(state: ResearchState, citing_titles: dict[str, str] | None = None) -> list[Claim]:
    """按最新证据重建自动统计结论，保留模型/人工添加的结论。

    续跑或重新分类后，自动结论（运行规模、每篇代表作汇总、纳入证据逐句、
    身份核验）必须与最新证据一致；`source != auto` 的结论原样保留并重新编号。
    """

    if not state.evidence:
        return state.claims
    preserved = [item for item in state.claims if getattr(item, "source", "auto") != "auto"]
    auto = build_claims(state, citing_titles)
    for index, item in enumerate(preserved, start=len(auto) + 1):
        item.claim_id = f"claim-{index:04d}"
    state.claims = auto + preserved
    return state.claims


TEAM_LABELS = {
    "target_author": "目标作者参与",
    "shared_author": "有共同作者",
    "unknown": "署名关系待核",
    "disjoint": "未发现共同署名",
}


def team_audit(state):
    """Count distinct edges and citing papers separately from the number of excerpts."""
    result = {}
    for relation, label in TEAM_LABELS.items():
        edges = {c.citation_id: c.citing_paper_id for c in state.candidate_citations
                 if c.team_relation == relation}
        verified = [e for e in state.evidence if e.citation_id in edges
                    and e.verification_status == VerificationStatus.VERIFIED]
        adopted = [e for e in verified if e.included and e.adoption_verified]
        result[relation] = {
            "label": label,
            "candidate_edges": len(edges),
            "verified_edges": len({e.citation_id for e in verified}),
            "verified_quotes": len(verified),
            "adoption_edges": len({e.citation_id for e in adopted}),
            "adoption_papers": sorted({edges[e.citation_id] for e in adopted}),
            "adoption_evidence": [e.evidence_id for e in adopted],
        }
    return result
