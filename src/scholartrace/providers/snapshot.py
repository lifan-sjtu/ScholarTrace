"""Reuse only citation metadata, fetching current target records and PDFs separately."""

from pathlib import Path

from ..storage.artifacts import RunStore
from .openalex import OpenAlexClient


class SnapshotGraph(OpenAlexClient):
    def __init__(self, root, run_id):
        if not (Path(root) / run_id).is_dir():
            raise ValueError(f"候选快照不存在：{run_id}")
        source = RunStore(root, run_id)
        self.targets = source.read_json("representative_papers.json")
        self.edges = source.read_json("candidate_citations.json")
        self.works = {w["paper_id"]: w for w in source.read_json("citing_works.json")}
        self.urls = {d["paper_id"]: d["url"] for d in source.read_json("documents.json")
                     if d["parse_status"] == "parsed"}
        super().__init__()

    def list_author_works(self, author_id, **kwargs):
        records = [self.get_work(p["external_ids"]["openalex"][0]) for p in self.targets]
        return [w for w in records if any(
            (a.get("author", {}).get("id") or "").endswith("/" + author_id)
            for a in w.get("authorships", [])
        )]

    def list_citing_works(self, work_id, *, from_year=None, to_year=None, **kwargs):
        records = []
        for edge in self.edges:
            if edge["cited_paper_id"] != "openalex:" + work_id or edge["source"] != "openalex":
                continue
            pid = edge["citing_paper_id"]
            w = self.works[pid]
            if not w["year"] or not (from_year or 0) <= w["year"] <= (to_year or 9999):
                continue
            records.append({
                "_incomplete_byline": w.get("incomplete_byline", False),
                "id": pid.removeprefix("openalex:"), "doi": w["doi"], "title": w["title"],
                "publication_year": w["year"], "cited_by_count": w["citation_count"],
                "primary_location": {"pdf_url": self.urls.get(pid) or (w.get("primary_location") or {}).get("pdf_url")},
                "authorships": [{"author": {"display_name": a["name"], "orcid": a.get("orcid"),
                                  "id": (a.get("author_id") or "").removeprefix("openalex:")},
                                 "institutions": [{"display_name": i} for i in a.get("institutions", [])]}
                                for a in w["authors"]],
            })
        return records
