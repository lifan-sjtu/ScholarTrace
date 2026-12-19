"""Reconcile one run's retrieval counts, PDF hashes and page-level quotes."""

import hashlib
import json
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from scholartrace.research.fulltext import extract_pages
from scholartrace.tools.builtin import pdf_title_conflict


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def audit(folder):
    def read(name):
        return json.loads((folder / f"{name}.json").read_text(encoding="utf8"))

    stats = read("recall")
    state = read("checkpoint")["state"]
    citations = state["candidate_citations"]
    docs = state["documents"]
    evidence = state["evidence"]
    errors = []
    works = {w["paper_id"]: w for w in read("citing_works")}
    by_id = {c["citation_id"]: c for c in citations}
    targets = {a["author_id"] for a in state["authors"]}
    overlap = []
    for item in evidence:
        if not item["included"]:
            continue
        edge = by_id.get(item["citation_id"], {})
        authors = works.get(edge.get("citing_paper_id"), {}).get("authors") or []
        if any(a.get("author_id") in targets for a in authors):
            overlap.append(item["evidence_id"])
    if len(by_id) != len(citations) or len({
        (c["cited_paper_id"], c["citing_paper_id"]) for c in citations
    }) != len(citations):
        errors.append("duplicate candidate ID or edge")
    if any(c["citing_paper_id"] not in works for c in citations):
        errors.append("missing metadata")
    selected = Counter(c["cited_paper_id"] for c in citations)
    if set(stats) != set(selected):
        errors.append("target mismatch")
    for target, row in stats.items():
        if (sum(row["raw"].values()) != sum(row[k] for k in ("filtered", "within", "cross", "unique"))
                or row["selected"] != selected[target] or row["selected"] > row["unique"]):
            errors.append(f"counts: {target}")
    checked = set()
    pages = {}
    doc_ids = {}
    arxiv = set()
    conflicts = []
    titles = {c["citing_paper_id"]: c["citing_title"] for c in citations}
    for doc in docs:
        path = Path(doc["local_path"])
        did = doc["document_id"]
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha256"]:
            errors.append(f"hash: {did}")
            continue
        doc_ids[did] = doc["paper_id"]
        if urlparse(doc["url"] or "").hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            arxiv.add(did)
        extracted = extract_pages(path)
        if extracted and pdf_title_conflict(titles.get(doc["paper_id"], ""), extracted[0].text):
            conflicts.append(did)
        for page in extracted:
            pages[did, page.page] = normalize(page.text)
    for item in evidence:
        if item["verification_status"] != "verified":
            continue
        did = item["document_id"]
        cite = by_id.get(item["citation_id"])
        if (did in conflicts or not cite or cite["citing_paper_id"] != doc_ids.get(did) or not item["quote"]
                or normalize(item["quote"]) not in pages.get((did, item["page"]), "")):
            errors.append(f"quote or link: {item['evidence_id']}")
        else:
            checked.add(item["evidence_id"])
    return {
        "run_id": folder.name, "per_target": stats,
        "raw": {k: sum(r["raw"].get(k, 0) for r in stats.values())
                for k in ("openalex", "semantic_scholar", "arxiv", "opencitations")},
        "arxiv_role": "PDF host only", "arxiv_documents": len(arxiv),
        "arxiv_checked_quotes": sum(e["document_id"] in arxiv and e["evidence_id"] in checked for e in evidence),
        **{k: sum(r[k] for r in stats.values()) for k in ("within", "cross", "filtered", "unique", "selected")},
        "selected_primary_source": dict(Counter(c["source"] for c in citations)),
        "unique_citing_ids": len({c["citing_paper_id"] for c in citations}),
        "included_with_target_author": overlap,
        "pdf_title_conflicts": conflicts, "documents": len(docs), "evidence": len(evidence), "checked_quotes": len(checked),
        "errors": errors,
    }


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(int(bool(result["errors"])))
