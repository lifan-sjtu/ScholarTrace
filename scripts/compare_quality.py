"""Compare finished runs offline. Never expose baseline data to the agent."""
import argparse
import hashlib
import json
import unicodedata
from collections import Counter
from pathlib import Path

import pymupdf


def compact(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def summarize(folder):
    def read(name, default=None):
        path = folder / f"{name}.json"
        if default is not None and not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf8"))

    manifest = read("run_manifest")
    if manifest["status"] != "completed":
        raise ValueError(f"Not completed: {folder}")
    documents = read("documents")
    pages = {}
    for doc in documents:
        path = folder / "pdfs" / Path(doc["local_path"].replace("\\", "/")).name
        if hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha256"]:
            raise ValueError(f"PDF hash mismatch: {path.name}")
        with pymupdf.open(path) as pdf:
            pages[doc["document_id"]] = [compact(page.get_text()) for page in pdf]
    ownership = read("work_ownership", [])
    allowed = {"openalex:" + w["id"].split("/")[-1] for w in ownership if w["status"] == "matched"}
    edges = {c["citation_id"]: c for c in read("candidate_citations")}
    evidence = [e for e in read("evidence") if e["verification_status"] == "verified"]
    bad = []
    for item in evidence:
        page = item["page"] or 0
        content = pages.get(item["document_id"], [])
        text = compact(item["quote"] or "")
        if not text or not 1 <= page <= len(content) or text not in content[page - 1]:
            bad.append(item["evidence_id"])
    accepted = [e for e in evidence if e["included"]]
    verified = {x["author_id"] for x in read("scholar_verification") if x["status"] == "verified"}

    def citing(item):
        return edges[item["citation_id"]]["citing_paper_id"]

    stats = read("recall")
    rows = []
    for paper in read("representative_papers"):
        pid = paper["paper_id"]
        if ownership and pid not in allowed:
            raise ValueError(f"Missing affiliation match: {pid}")
        subset = {i: c for i, c in edges.items() if c["cited_paper_id"] == pid}
        ids = {c["citing_paper_id"] for c in subset.values()}
        quotes = [e for e in evidence if e["citation_id"] in subset]
        rows.append(dict(title=paper["title"], candidates=len(subset),
                         unknown=sum(c["team_relation"] == "unknown" for c in subset.values()),
                         documents=sum(d["paper_id"] in ids for d in documents),
                         located=len({citing(e) for e in quotes}), quotes=len(quotes),
                         supports=len({citing(e) for e in quotes if e["included"]})))
    return dict(run=folder.name, commit=manifest["git_commit"], ownership=Counter(x["status"] for x in ownership),
                probes=sum(x.get("probe_attempts", 0) for x in read("live_coverage", {}).values()),
                sources={k: sum(s["raw"].get(k, 0) for s in stats.values())
                         for k in ("openalex", "semantic_scholar", "opencitations", "arxiv")},
                removed=sum(s["within"] + s["cross"] for s in stats.values()),
                unique_edges=sum(s["unique"] for s in stats.values()),
                signals=sum(bool(c["retrieval_signal"]) for c in edges.values()),
                teams=Counter(c["team_relation"] for c in edges.values()),
                documents=len(documents), located=len({citing(e) for e in evidence}),
                verified_quotes=len(evidence), unmatched_quotes=bad, included=len(accepted),
                support_papers=len({citing(e) for e in accepted}),
                disjoint_adoption_papers=len({citing(e) for e in accepted if e["adoption_verified"]
                                              and edges[e["citation_id"]]["team_relation"] == "disjoint"}),
                verified_profiles=len(verified),
                supports_with_verified_profile=len({citing(e) for e in accepted
                                                     if verified.intersection(e["notable_author_ids"] or [])}),
                targets=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps([summarize(folder) for folder in args.folders], ensure_ascii=False, indent=2))
