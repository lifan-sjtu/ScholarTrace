"""Audit a strict LLM run against the saved decisions, PDFs and current attribution gates."""
import json
import sys
from collections import Counter
from pathlib import Path

from audit_recall import audit

from scholartrace.config import load_config
from scholartrace.pipeline import load_state
from scholartrace.research.citations import team_relation
from scholartrace.research.synthesis import claim_problems, team_audit
from scholartrace.storage.artifacts import RunStore
from scholartrace.tools.builtin import _first_surname, _quote_targets_paper, distinct_mentions


def audit_llm(folder, *, report=False):
    result = audit(folder)
    errors = result["errors"]
    store = RunStore(folder.parent, folder.name)
    cfg = load_config(folder / "input.yaml")
    manifest = store.read_json("run_manifest.json")
    state = load_state(store)
    calls = [json.loads(line) for line in (folder / "llm_responses.jsonl").read_text(encoding="utf8").splitlines()]
    tools = [json.loads(line) for line in (folder / "tool_calls.jsonl").read_text(encoding="utf8").splitlines()]
    if not tools or tools[-1]["tool"] != "finish" or not tools[-1]["ok"]:
        errors.append("missing successful finish")
    plans = [c for c in calls if c["kind"] == "decide"]
    classifications = [c for c in calls if "citation_types" in (c.get("response") or {})]
    if manifest["status"] != "completed" or not cfg.agent.strict_llm or cfg.classification.mode != "llm":
        errors.append("incomplete or non-strict run")
    if any(c.get("local_policy") or c.get("cache_hit") or c.get("error") for c in calls):
        errors.append("local policy, cache hit or model error")
    if any({"recommended_action", "next_step_hint"} & c["request"]["context"].keys() for c in plans):
        errors.append("controller recommendation")
    if any(d.decision_source != "llm" for d in state.decisions):
        errors.append("non-model decision")
    if state.pending_pairs() or any(not e.reason or not e.citation_types for e in state.evidence):
        errors.append("pending evidence")
    if len(classifications) != len(state.evidence):
        errors.append("classification count mismatch")
    errors.extend(claim_problems(state.claims, state.evidence))
    edges = {c.citation_id: c for c in state.candidate_citations}
    papers = {p.paper_id: p for p in state.representative_papers}
    checked_ids = {"openalex:" + wid for wid in cfg.run.selection.check_citing_ids}
    parsed = {d.paper_id for d in state.documents if d.parse_status == "parsed"}
    by_target = {pid: len({c.citing_paper_id for c in edges.values()
                            if c.cited_paper_id == pid and c.citing_paper_id in parsed}) for pid in papers}
    if len(parsed) < cfg.run.selection.min_documents or any(
        count < cfg.run.selection.min_documents_per_paper for count in by_target.values()
    ):
        errors.append("insufficient parsed documents")
    if len({d.sha256 for d in state.documents}) != len(state.documents):
        errors.append("duplicate PDF")
    works = {w["paper_id"]: w for w in store.read_json("citing_works.json")}
    adoption_checks = []
    excluded = []
    for edge in edges.values():
        items = [e for e in state.evidence if e.citation_id == edge.citation_id and e.offsets and e.quote]
        if len(items) > 1:
            from types import SimpleNamespace

            spans = [SimpleNamespace(page=(e.document_id, e.page), start=e.offsets[0], end=e.offsets[1],
                                     quote=e.quote, evidence_id=e.evidence_id) for e in items]
            keep = {m.evidence_id for m in distinct_mentions(spans)}
            excluded.extend(e.evidence_id for e in items if e.evidence_id not in keep)
    for e in state.evidence:
        if e.evidence_id in excluded:
            continue
        edge = edges[e.citation_id]
        paper = papers[edge.cited_paper_id]
        if e.adoption_verified and e.included:
            work = works[edge.citing_paper_id]
            target = state.authors[0]
            relation, _ = team_relation(paper, work, target.author_id, target.orcid)
            if relation != edge.team_relation:
                errors.append(f"byline mismatch: {e.evidence_id}")
            oa = all(a.author_id for a in paper.authors) and all(a.get("author_id") for a in work["authors"])
            s2 = all(a.s2_id for a in paper.authors) and all(a.get("s2_id") for a in work["authors"])
            if edge.team_relation == "disjoint" and not (oa or s2):
                errors.append(f"incomplete adopted byline: {e.evidence_id}")
            adoption_checks.append({"evidence": e.evidence_id, "paper": edge.citing_paper_id,
                                    "recheck": edge.citing_paper_id in checked_ids,
                                    "page": e.page, "relation": edge.team_relation,
                                    "complete_openalex": oa, "complete_s2": s2})
        if e.verification_status == "verified" and not _quote_targets_paper(e.quote or "", paper.title, _first_surname([a.name for a in paper.authors]),
                                    paper.year, edge.reference_marker or ""):
            excluded.append(e.evidence_id)
            if e.included:
                errors.append(f"unsupported positive claim: {e.evidence_id}")
    reviewed = state.model_copy(update={"evidence": [e for e in state.evidence if e.evidence_id not in excluded]})
    if report and not errors:
        from scholartrace.reporting.report import render_report
        from scholartrace.research.synthesis import build_claims

        titles = {c.citing_paper_id: c.citing_title for c in state.candidate_citations}
        reviewed.claims = build_claims(reviewed, titles)
        errors.extend(claim_problems(reviewed.claims, reviewed.evidence))
        reviewed.stop_reason = f"原始短引 {len(state.evidence)} 条，归因复核后保留 {len(reviewed.evidence)} 条"
        html = render_report(
            reviewed,
            scope={"代表作范围": "、".join(cfg.run.selection.target_work_ids) or "作者检索结果",
                   "指定复查的引用论文": "、".join(cfg.run.selection.check_citing_ids) or "无",
                   "每篇已解析全文数": str(by_target),
                   "候选元数据快照": cfg.agent.candidate_snapshot or "实时检索",
                   "模型": manifest["model"], "复核移除": "、".join(excluded) or "无"},
            documents_by_id={doc.document_id: doc for doc in state.documents},
            citations_by_id=edges, citing_titles=titles,
        )
        (folder / "reviewed_report.html").write_text(html, encoding="utf8")
    disjoint = {row["paper"] for row in adoption_checks if row["relation"] == "disjoint"}
    result.update(new_disjoint_adoptions=sorted(disjoint - checked_ids),
                  rechecked_disjoint_adoptions=sorted(disjoint & checked_ids),
                  rejected_actions=sum(not t["ok"] for t in tools), documents_per_target=by_target, adoption_checks=adoption_checks, model=manifest["model"], candidate_snapshot=cfg.agent.candidate_snapshot,
                  calls=len(calls), decisions=len(plans), classifications=len(classifications),
                  verifications=dict(Counter(v.status.value for v in state.verifications)),
                  excluded=excluded, retained=len(reviewed.evidence), teams=team_audit(reviewed))
    return result


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    summary = audit_llm(folder, report=True)
    (folder / "llm_audit.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    sys.exit(int(bool(summary["errors"])))
