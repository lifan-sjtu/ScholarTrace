"""Revalidate all model verdicts after a completed live run. Never change original results."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from audit_llm import byline_groups

from scholartrace.config import load_config
from scholartrace.pipeline import build_context
from scholartrace.providers import ProviderError
from scholartrace.research.citations import confirmed_byline, team_relation
from scholartrace.research.fulltext import extract_pages
from scholartrace.research.guards import GuardSwitches, apply_guards
from scholartrace.research.reflection import original_span
from scholartrace.schemas import CitationType, Paper, Sentiment
from scholartrace.tools.builtin import (
    _first_surname,
    _match_reference_entry,
    _quote_targets_paper,
    resolved_implementation_marker,
)


def review(folder):
    def read(name):
        return json.loads((folder / (name + ".json")).read_text(encoding="utf8"))

    cfg = load_config(folder / "input.yaml")
    if read("run_manifest")["status"] != "completed" or read("llm_audit")["errors"]:
        raise ValueError("Requires completed and audited run")
    works = {w["paper_id"]: w for w in read("citing_works")}
    edges = {e["citation_id"]: e for e in read("candidate_citations")}
    papers = {p["paper_id"]: Paper.model_validate(p) for p in read("representative_papers")}
    target = read("authors")[0]
    ctx = build_context(cfg)
    updates = {}
    try:
        for p in papers.values():
            if all(a.s2_id for a in p.authors) or not p.doi:
                continue
            try:
                meta = ctx.semantic_scholar.get_paper("DOI:" + p.doi, fields="authors,title,externalIds")
            except ProviderError:
                continue
            ids = confirmed_byline(p, meta)
            for a, sid in zip(p.authors, ids, strict=False):
                a.s2_id = sid
            if ids:
                updates[p.paper_id] = ids
    finally:
        ctx.close()
    relations = {k: team_relation(papers[c["cited_paper_id"]], works[c["citing_paper_id"]],
                                  target["author_id"], target["orcid"])[0] for k, c in edges.items()}
    texts = {}
    for doc in read("documents"):
        path = Path(doc["local_path"])
        if hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha256"]:
            raise ValueError(doc["document_id"])
        texts[doc["document_id"]] = extract_pages(path)
    logs = {r["evidence_id"]: r for r in map(json.loads, (folder / "reflection.jsonl").read_text(encoding="utf8").splitlines())}
    accepted = []
    adoptions = set()
    for e in read("evidence"):
        if e["verification_status"] != "verified":
            continue
        edge = edges[e["citation_id"]]
        p = papers[edge["cited_paper_id"]]
        pages = texts[e["document_id"]]
        log = logs[e["evidence_id"]]
        verdict = log.get("review") or {}
        support = str(verdict.get("support") or "").strip()
        if not verdict.get("labels") or not 12 <= len(support) <= 360:
            continue
        page = next((a.text for a in pages if a.page == verdict.get("page")), "")
        exact = next((match for s in log.get("spans", []) if s["page"] == verdict.get("page")
                      and (match := original_span(page[s["start"]:s["end"]], support))), "")
        if not exact:
            continue
        quote = e["quote"]
        surname = _first_surname([a.name for a in p.authors])
        ref = _match_reference_entry(pages, p.title, surname, p.year, p.doi)
        if not ref or not _quote_targets_paper(quote, p.title, surname, p.year, ref["marker"]):
            continue
        marker = resolved_implementation_marker(pages, p, quote)
        outcome = apply_guards(quote, [CitationType(t) for t in verdict["labels"]], Sentiment(verdict["polarity"]),
                               verdict["reason"], section=e["section"], verified=True, target_title=p.title,
                               resolved_marker=marker, switches=GuardSwitches(allow_upgrade=False))
        if (not outcome.included or not outcome.adopted or relations[e["citation_id"]] != "disjoint"
                or not marker or exact not in quote):
            continue
        adoptions.add(edge["citing_paper_id"])
        accepted.append(dict(evidence=e["evidence_id"], title=edge["citing_title"], page=e["page"],
                             reference=ref["marker"], bibliography_page=ref["page"], support=exact,
                             original=e["adoption_verified"] and e["included"], labels=verdict["labels"]))
    return dict(checked_documents=len(texts), checked_quotes=len(logs), bylines_updated=updates,
                teams=dict(Counter(relations.values())), accepted=accepted, groups=byline_groups(adoptions, works))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    result = review(folder)
    (folder / "independent_audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(len(result["accepted"]), len(result["groups"]))
