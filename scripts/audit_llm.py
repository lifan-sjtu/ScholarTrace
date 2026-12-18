"""Audit a strict LLM run against the saved decisions, PDFs and current attribution gates."""
import json
import sys
from collections import Counter
from pathlib import Path

from audit_recall import audit

from scholartrace.config import load_config
from scholartrace.pipeline import load_state
from scholartrace.research.synthesis import claim_problems, team_audit
from scholartrace.storage.artifacts import RunStore
from scholartrace.tools.builtin import _first_surname, _quote_targets_paper


def audit_llm(folder, *, report=False):
    result = audit(folder)
    errors = result["errors"]
    store = RunStore(folder.parent, folder.name)
    cfg = load_config(folder / "input.yaml")
    manifest = store.read_json("run_manifest.json")
    state = load_state(store)
    calls = [json.loads(line) for line in (folder / "llm_responses.jsonl").read_text(encoding="utf8").splitlines()]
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
    excluded = []
    for e in state.evidence:
        edge = edges[e.citation_id]
        paper = papers[edge.cited_paper_id]
        if not _quote_targets_paper(e.quote or "", paper.title, _first_surname([a.name for a in paper.authors]),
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
            scope={"候选元数据快照": cfg.agent.candidate_snapshot or "实时检索",
                   "模型": manifest["model"], "复核移除": "、".join(excluded) or "无"},
            documents_by_id={doc.document_id: doc for doc in state.documents},
            citations_by_id=edges, citing_titles=titles,
        )
        (folder / "reviewed_report.html").write_text(html, encoding="utf8")
    result.update(model=manifest["model"], candidate_snapshot=cfg.agent.candidate_snapshot,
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
