"""Independent post-run validation of every downloaded PDF, with a separate output directory."""
import argparse
import hashlib
import json
from pathlib import Path

from scholartrace.config import load_config
from scholartrace.core.budget import Budget
from scholartrace.core.state import ResearchState
from scholartrace.llm.client import from_env
from scholartrace.llm.logged import LoggingLLM
from scholartrace.pipeline import build_context
from scholartrace.schemas import Evidence, WorkflowStage
from scholartrace.storage.artifacts import RunStore
from scholartrace.tools.builtin import ClassifyCitationTool, LocateCitationTool, VerifyScholarTool


def recheck(folder, output):
    def read(name):
        return json.loads((folder / f"{name}.json").read_text(encoding="utf8"))

    if read("run_manifest")["status"] != "completed":
        raise ValueError("Only completed runs can be audited")
    cfg = load_config(folder / "input.yaml")
    if not cfg.agent.strict_llm or cfg.classification.mode != "llm" or not cfg.classification.reflect:
        raise ValueError("Requires strict model and reflection")
    state = ResearchState(run_id=output.name, stage=WorkflowStage.CITATION_ANALYSIS,
                          authors=read("authors"), representative_papers=read("representative_papers"),
                          candidate_citations=read("candidate_citations"), documents=read("documents"))
    for c in state.candidate_citations:
        c.reference_marker = None
    output.mkdir(parents=True, exist_ok=False)
    store = RunStore(output.parent, output.name)
    ctx = build_context(cfg, store)
    try:
        ctx.llm = LoggingLLM(from_env(settings=cfg.llm), store, cache=False)
        ctx.llm.tool_budget = Budget(cfg.run.budget)
        ctx.works = {w["paper_id"]: w for w in read("citing_works")}

        def invoke(tool, **args):
            result = tool(ctx).run(args, state)
            if not result.ok:
                raise RuntimeError(result.error)
            return result.data

        for doc in state.documents:
            path = Path(doc.local_path)
            if path.resolve().parent != (folder / "pdfs").resolve() or hashlib.sha256(path.read_bytes()).hexdigest() != doc.sha256:
                raise ValueError(doc.document_id)
            for edge in state.candidate_citations:
                if edge.citing_paper_id != doc.paper_id:
                    continue
                result = invoke(LocateCitationTool, document_id=doc.document_id, paper_id=edge.cited_paper_id)
                for row in result["evidence"]:
                    e = Evidence.model_validate(row)
                    state.evidence.append(e)
                    patch = invoke(ClassifyCitationTool, evidence_id=e.evidence_id)["updates"][0]["patch"]
                    store.append_jsonl("readings.jsonl", {**row, **patch, "team": edge.team_relation,
                                       "marker": result["updates"][0]["patch"]["reference_marker"]})
                store.append_jsonl("coverage.jsonl", {"document": doc.document_id, "edge": edge.citation_id,
                                                       "quotes": len(result["evidence"])})
        for key in sorted({k for e in state.evidence for k in e.notable_author_ids}):
            record = invoke(VerifyScholarTool, author_id=key)["verifications"][0]
            store.append_jsonl("checks.jsonl", record)
        store.write_json("summary.json", {"documents": len(state.documents), "quotes": len(state.evidence),
                                           "llm_calls": ctx.llm.tool_budget.used.llm_calls})
    finally:
        ctx.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    recheck(args.folder, args.output)
