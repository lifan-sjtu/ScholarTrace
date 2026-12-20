"""Audit a strict LLM run against the saved decisions, PDFs and current attribution gates."""
import argparse
import json
from collections import Counter
from pathlib import Path

from audit_recall import audit

from scholartrace.config import load_config
from scholartrace.pipeline import load_state
from scholartrace.research.citations import name_key, team_relation
from scholartrace.research.fulltext import extract_pages
from scholartrace.research.synthesis import claim_problems, team_audit
from scholartrace.storage.artifacts import RunStore
from scholartrace.tools.builtin import (
    _first_surname,
    _match_reference_entry,
    _quote_targets_paper,
    distinct_mentions,
    resolved_implementation_marker,
)


def byline_groups(paper_ids, works):
    """Group papers connected by a common author ID or normalized name, including indirect links."""
    groups = []
    for pid in sorted(paper_ids):
        identities = set()
        for author in works[pid]["authors"]:
            identities.update((k, author[k]) for k in ("author_id", "s2_id", "orcid") if author.get(k))
            if name := name_key(author.get("name") or ""):
                identities.add(("name", name))
        papers = {pid}
        remaining = []
        for keys, members in groups:
            if identities & keys:
                identities.update(keys)
                papers.update(members)
            else:
                remaining.append((keys, members))
        groups = [*remaining, (identities, papers)]
    return sorted(sorted(papers) for _, papers in groups)


def download_records(data):
    if "documents" in data:
        return data["documents"]
    # Older logs truncated long batches after the first field. Decode only a complete
    # leading documents array. Never infer missing IDs or hashes from the end state.
    prefix = '{"documents": '
    preview = data.get("preview") or ""
    if data.get("truncated") and preview.startswith(prefix):
        try:
            docs, end = json.JSONDecoder().raw_decode(preview, len(prefix))
        except ValueError:
            return []
        if isinstance(docs, list) and preview[end:end+1] in (",", "}"):
            return docs
    return []


def autonomy_checks(folder, cfg, manifest, stats, plans, edges, documents, tools):
    selection = cfg.run.selection
    initial = plans[0]["request"]["context"]["state"]["counts"] if plans else {}
    successful = [t for t in tools if t["tool"] == "find_open_version" and t["ok"]]
    trace = set()
    for plan in plans:
        decision = plan.get("response") or {}
        if decision.get("action") != "find_open_version":
            continue
        args = decision.get("arguments") or {}
        ids = args.get("paper_ids") or [args.get("paper_id")]
        requested = {edges[key].citing_paper_id if key in edges else key for key in ids}
        for call in successful:
            if call["arguments"] == args:
                for doc in download_records(call["data"]):
                    if doc["paper_id"] in requested:
                        trace.add((doc["document_id"], doc["paper_id"], doc["sha256"]))
    return {
        "no_manual_selection": not (selection.check_citing_ids or selection.exclude_paper_ids
                                    or any(row.get("checked_ids") for row in stats.values())),
        "live_candidates": not cfg.agent.candidate_snapshot,
        "fresh_start": manifest.get("resumed_from") is None and bool(initial) and not any(initial.values()),
        "isolated_pdfs": bool(documents) and all(
            d.local_path and Path(d.local_path).resolve().parent == (folder / "pdfs").resolve() for d in documents
        ),
        "model_selected_documents": bool(documents) and all(
            (d.document_id, d.paper_id, d.sha256) in trace for d in documents
        ),
    }


def audit_selection(store, cfg, papers, calls):
    if not store.exists("selection_decision.json") or not store.exists("publication_discovery.json"):
        return {"live_selection": False}
    selection = store.read_json("selection_decision.json")
    discovery = store.read_json("publication_discovery.json")
    ids = [p.paper_id for p in papers]
    pool = {row[0] for row in selection["pool"]}
    verified = {"openalex:" + url.split("/")[-1] for url in discovery["verified"]}
    return {
        "no_seed_papers": not cfg.run.selection.target_work_ids and not cfg.target.notable_citers,
        "verified_pool": bool(ids) and set(ids) <= pool <= verified,
        "live_selection": ids == selection["decision"]["ids"] and any(
            c["kind"] == "complete_json" and c.get("response") == selection["decision"]
            and json.loads(c["request"]["user"])["id_title_year_doi_citations_team_size"] == selection["pool"]
            for c in calls
        ),
    }


def audit_readings(store, state, documents, errors):
    rows = [json.loads(line) for line in (store.run_dir / "reflection.jsonl").read_text(encoding="utf8").splitlines()]
    expected = {e.evidence_id: e.document_id for e in state.evidence if e.verification_status == "verified" and e.offsets}
    if len(rows) != len(expected) or {r["evidence_id"]: r["document_id"] for r in rows} != expected:
        errors.append("reflection coverage mismatch")
    pages = {}
    for row in rows:
        support = row.get("support")
        if not support:
            continue
        doc = row["document_id"]
        if doc not in pages:
            pages[doc] = {p.page: p.text for p in extract_pages(Path(documents[doc].local_path))}
        if (not support["text"] or pages[doc].get(support["page"], "")[support["start"]:support["end"]] != support["text"]
                or not any(b["page"] == support["page"] and b["start"] <= support["start"] < support["end"] <= b["end"]
                           for b in row["spans"])):
            errors.append("reflection support mismatch " + row["evidence_id"])
    return {"actions": dict(Counter(r["action"] for r in rows)), "changed": sum(r["changed"] for r in rows),
            "anchored": sum("support" in r for r in rows),
            "with_table_candidates": sum(any(b["kind"] == "table_candidate" for b in r.get("spans", [])) for r in rows)}


def audit_llm(folder, *, report=False, autonomous=False, unseeded=False):
    autonomous = autonomous or unseeded
    result = audit(folder)
    errors = result["errors"]
    store = RunStore(folder.parent, folder.name)
    cfg = load_config(folder / "input.yaml")
    manifest = store.read_json("run_manifest.json")
    state = load_state(store)
    if state is None or manifest.get("status") == "running":
        errors.append("final run artifacts unavailable; wait for research to finish")
        return result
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
    if autonomous:
        checks = autonomy_checks(folder, cfg, manifest, result["per_target"], plans, edges, state.documents, tools)
        if unseeded:
            checks.update(audit_selection(store, cfg, state.representative_papers, calls))
        result["autonomy"] = checks
        errors.extend(f"autonomy: {name}" for name, passed in checks.items() if not passed)
    papers = {p.paper_id: p for p in state.representative_papers}
    checked_ids = {"openalex:" + wid for wid in cfg.run.selection.check_citing_ids}
    parsed = {d.paper_id for d in state.documents if d.parse_status == "parsed"
              and d.document_id not in result["pdf_title_conflicts"]}
    result["usable_documents"] = len(parsed)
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
    revised = {}
    result["reference_corrections"] = {}
    result["non_fulltext_contexts"] = sum(e.verification_status != "verified" for e in state.evidence)
    documents = {doc.document_id: doc for doc in state.documents}
    alias_logs = {}
    if cfg.classification.reflect:
        if store.exists("reflection.jsonl"):
            alias_logs = {row["evidence_id"]: row for row in
                          map(json.loads, (folder / "reflection.jsonl").read_text(encoding="utf8").splitlines())
                          if row.get("bound_alias")}
            result["reflection"] = audit_readings(store, state, documents, errors)
        else:
            errors.append("missing reflections")
    excluded = []
    for edge in edges.values():
        items = [e for e in state.evidence if e.citation_id == edge.citation_id and e.offsets and e.quote]
        if items and edge.reference_marker and edge.reference_marker.endswith("."):
            paper = papers[edge.cited_paper_id]
            pdf = documents.get(items[0].document_id)
            if pdf and pdf.local_path and Path(pdf.local_path).is_file():
                ref = _match_reference_entry(extract_pages(Path(pdf.local_path)), paper.title,
                                             _first_surname([a.name for a in paper.authors]), paper.year, paper.doi)
                updated = ref["marker"] if ref else None
                if updated != edge.reference_marker:
                    result["reference_corrections"][edge.citation_id] = [edge.reference_marker, updated]
                    if updated:
                        edge.reference_marker = updated
                    else:
                        excluded.extend(e.evidence_id for e in items)
                        if any(e.included for e in items):
                            errors.append(f"unresolved positive marker: {edge.citation_id}")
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
        if autonomous and e.verification_status == "verified" and edge.team_relation == "disjoint":
            # Re-evaluate only the verification gate on the original model labels.
            # Keep original outcomes and counts intact for the autonomous benchmark.
            from scholartrace.research.guards import GuardSwitches, apply_guards

            marker = alias = None
            if e.document_id in documents and (e.included or e.citation_types):
                pages = extract_pages(Path(documents[e.document_id].local_path))
                marker = resolved_implementation_marker(pages, paper, e.quote)
                if e.evidence_id in alias_logs:
                    from scholartrace.research.attribution import binding

                    row = alias_logs[e.evidence_id]
                    support = row.get("support") or {}
                    alias = binding(pages, e.quote, marker, support.get("text"), support.get("page"))
                    if alias != row["bound_alias"]:
                        errors.append(f"alias replay mismatch: {e.evidence_id}")
            outcome = apply_guards(e.quote or "", e.citation_types, e.sentiment, "", section=e.section,
                                   target_title=paper.title, verified=True, resolved_marker=marker, bound_alias=alias,
                                   switches=GuardSwitches(allow_upgrade=False))
            if outcome.adopted and outcome.included and _quote_targets_paper(
                e.quote or "", paper.title, _first_surname([a.name for a in paper.authors]),
                paper.year, edge.reference_marker or ""
            ):
                target = state.authors[0]
                relation, _ = team_relation(paper, works[edge.citing_paper_id], target.author_id, target.orcid)
                if relation != "disjoint":
                    errors.append(f"revised byline mismatch: {e.evidence_id}")
                else:
                    record = {"evidence": e.evidence_id, "page": e.page}
                    if (marker or "").startswith("metric:"):
                        from scholartrace.research.attribution import metric_chain

                        record["metric_chain"] = metric_chain(pages, e.quote, marker.split(":", 1)[1])
                    revised.setdefault(edge.citing_paper_id, []).append(record)
        if e.adoption_verified and e.included:
            work = works[edge.citing_paper_id]
            target = state.authors[0]
            relation, _ = team_relation(paper, work, target.author_id, target.orcid)
            if e.verification_status != "verified" or not e.quote or not e.page:
                errors.append(f"adoption without verified quote: {e.evidence_id}")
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
    if autonomous:
        result["post_run_guard_review"] = {
            "disjoint_adoptions": revised,
            "byline_groups": byline_groups(revised, works),
            "added_papers": sorted(set(revised) - disjoint),
            "removed_papers": sorted(disjoint - set(revised)),
        }
    result["retained_fulltext_quotes"] = sum(e.verification_status == "verified" for e in reviewed.evidence)
    result.update(disjoint_adoption_byline_groups=byline_groups(disjoint, works),
                  documents_with_verified_quotes=len({e.document_id for e in reviewed.evidence
                                                      if e.verification_status == "verified"}),
                  new_disjoint_adoptions=sorted(disjoint - checked_ids),
                  rechecked_disjoint_adoptions=sorted(disjoint & checked_ids),
                  rejected_actions=sum(not t["ok"] for t in tools), documents_per_target=by_target, adoption_checks=adoption_checks, model=manifest["model"], candidate_snapshot=cfg.agent.candidate_snapshot,
                  calls=len(calls), decisions=len(plans), classifications=len(classifications),
                  verifications=dict(Counter(v.status.value for v in state.verifications)),
                  excluded=excluded, retained=len(reviewed.evidence), teams=team_audit(reviewed))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--autonomous", action="store_true", help="Require live unseeded selection and isolated PDFs")
    parser.add_argument("--unseeded", action="store_true", help="Also require live model selection of representative papers")
    args = parser.parse_args()
    folder = args.folder
    summary = audit_llm(folder, report=True, autonomous=args.autonomous, unseeded=args.unseeded)
    (folder / "llm_audit.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    raise SystemExit(int(bool(summary["errors"])))
