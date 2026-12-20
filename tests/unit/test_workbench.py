import json
from types import SimpleNamespace

import pytest

from scholartrace.config import load_config
from scholartrace.core.budget import BudgetExhausted
from scholartrace.core.controller import Controller
from scholartrace.llm.logged import LoggingLLM
from scholartrace.reporting.workbench import configure, details

DATA = dict(profile="course", papers=2, minimum=1, cap=3, candidates=20,
            start=2015, end=2026, calls=80, mode="dry")


def test_autonomous_profile(tmp_path):
    cfg = configure(dict(DATA, profile="autonomous", papers=4), tmp_path)
    assert cfg.classification.reflect and cfg.agent.strict_llm
    assert not cfg.run.selection.target_work_ids and not cfg.run.selection.check_citing_ids
    assert not cfg.agent.candidate_snapshot and not cfg.evaluation.cache_llm_responses


def test_clean_custom_profile(tmp_path):
    cfg = configure(dict(DATA, profile="custom", name="A B", aid="A456", institution="X"), tmp_path)
    assert cfg.target.openalex_id == "A456" and cfg.target.affiliations == ["X"]
    assert cfg.run.selection.target_work_ids == [] and cfg.run.selection.check_citing_ids == []
    assert cfg.agent.strict_llm and cfg.classification.mode == "llm" and cfg.agent.candidate_snapshot is None
    assert cfg.run.selection.min_documents == 2
    assert cfg.run.budget.max_llm_calls == 80


@pytest.mark.parametrize("change", [dict(minimum=4), dict(candidates=2), dict(start=2025),
                                    dict(profile="custom", name="No ID"), dict(calls=1001)])
def test_invalid_job_rejected(change, tmp_path):
    with pytest.raises(ValueError):
        configure(dict(DATA, **change), tmp_path)


def test_failed_audit_does_not_promote_results(tmp_path):
    (tmp_path / "llm_audit.json").write_text(json.dumps({"autonomy": {"fresh": True}, "errors": ["failed"]}))
    (tmp_path / "reviewed_report.html").touch()
    result = details(tmp_path)
    assert result["groups"] is None and result["audit"] == "failed"
    assert "reviewed_report.html" not in result["files"]


def test_strict_budget_charges_tool_calls():
    cfg = load_config("configs/pure_llm.yaml")
    cfg.run.budget.max_llm_calls = 2
    llm = LoggingLLM(SimpleNamespace(supports_generation=True, complete_json=lambda **kw: {}), cache=False)
    ctrl = Controller(config=cfg, registry=None, llm=llm)
    ctrl.budget.consume_llm()
    llm.complete_json(system="rating", user="quote")
    with pytest.raises(BudgetExhausted):
        llm.complete_json(system="ranking", user="second")
    assert ctrl.budget.used.llm_calls == 2


def test_stream_download_limits_and_borrowed_client(tmp_path):
    import httpx

    from scholartrace.providers import ProviderError
    from scholartrace.research.fulltext import download_pdf

    transport = httpx.MockTransport(lambda req: httpx.Response(200, content=b"%PDF" + b"A" * 21000))
    with httpx.Client(transport=transport) as client:
        with pytest.raises(ProviderError, match="过大"):
            download_pdf("https://example.org/paper", tmp_path, client=client, max_bytes=20000)
        assert not list(tmp_path.iterdir())
        path, _ = download_pdf("https://example.org/paper", tmp_path, client=client)
        assert path.stat().st_size == 21004 and not client.is_closed


def test_strict_incomplete_scope_cannot_be_completed(monkeypatch):
    from scholartrace import cli

    config = load_config("configs/pure_llm.yaml")
    state = SimpleNamespace(representative_papers=[1, 2], stop_reason="finish")
    ctrl = SimpleNamespace(config=config, _coverage_deficits=lambda _: {"p1": 2})
    manifest = SimpleNamespace()
    monkeypatch.setattr(cli, "_write_outputs", lambda *args: None)
    cli._finish_research(None, state, manifest, ctrl)
    assert manifest.status == "coverage_infeasible" and "p1" in manifest.stop_reason


def test_rejected_download_prompt_repeats_hard_budget():
    from scholartrace.prompts import build_decision_user_prompt

    ctx = {"finish_allowed": False, "papers": [{"paper_id": "p1", "remaining_downloads": 3}],
           "last_observation": {"ok": False, "error": "最多再下载 3 篇"}}
    text = build_decision_user_prompt(ctx, [{"name": "find_open_version"}])
    assert '下载硬上限' in text and '"p1": 3' in text
    assert text.endswith("最多再下载 3 篇")


def test_visual_scope_and_identity_fields(tmp_path):
    job = dict(DATA, profile="custom", name="李明", english="Ming Li",
               homepage="https://university.example/mli", orcid="0000-0001-8007-2503",
               strategy="cited", rule="method", searches=234, steps=145,
               focus="实验方法复用", sources=["openalex", "semantic_scholar"])
    cfg = configure(job, tmp_path)
    assert cfg.target.orcid == job["orcid"] and cfg.target.english_name == job["english"]
    assert cfg.target.homepage == job["homepage"] and cfg.target.research_direction == job["focus"]
    assert not cfg.target.notable_citers and not cfg.target.career
    assert cfg.run.selection.candidate_strategy == "cited"
    assert cfg.run.selection.representative_rule == "method"
    assert cfg.run.sources == job["sources"]
    assert (cfg.run.budget.max_steps, cfg.run.budget.max_search_calls) == (145, 234)
    for bad in (dict(orcid="0000-0001-8007-2504"), dict(homepage="file:///bad"), dict(sources=[]),
                dict(steps=-1), dict(focus="x"*301), dict(rule="untrusted"), dict(start=2027)):
        with pytest.raises(ValueError):
            configure({**job, **bad}, tmp_path)


def test_weighted_count_and_order(tmp_path):
    from scholartrace.research.live_selection import weighted_scores

    data = dict(DATA, profile="autonomous", papers=20, minimum=15, cap=20,
                w_method="100", w_citations="0", w_supply="0", w_linked="0")
    rules = configure(data, tmp_path).run.selection
    assert rules.min_documents == 300 and rules.representative_papers == 20
    papers = [SimpleNamespace(paper_id="a", citation_count=300), SimpleNamespace(paper_id="b", citation_count=5)]
    stats = {"a": {"quality": {"method_hint": 1}}, "b": {"quality": {"method_hint": 3}}}
    weights = rules.weights.model_dump()
    scores = weighted_scores(papers, stats, weights)
    assert scores["a"]["score"] < scores["b"]["score"]
    scores = weighted_scores(papers, stats, dict(weights, citations=100, method=0))
    assert scores["a"]["score"] > scores["b"]["score"]
    for override in [dict(papers=0), dict(papers=21), dict(w_method=0), dict(w_method=101)]:
        with pytest.raises(ValueError):
            configure({**data, **override}, tmp_path)


def test_direction_does_not_change_weights(tmp_path):
    job = dict(DATA, profile="autonomous", w_method=30, w_citations=25, w_supply=25, w_linked=20)
    cfg = configure(dict(job, focus="机器翻译、语义解析"), tmp_path)
    assert cfg.target.research_direction == "机器翻译、语义解析"
    assert cfg.run.selection.weights == configure(job, tmp_path).run.selection.weights
    assert "direction" not in cfg.run.selection.weights.model_dump()


def test_multi_direction_request(tmp_path):
    from scholartrace.research.live_selection import choose

    cfg = configure(dict(DATA, profile="autonomous", focus="机器翻译、语义解析", w_method=30,
                         w_citations=25, w_supply=25, w_linked=20), tmp_path)
    calls = []

    def complete_json(system, user):
        calls.append(json.loads(user))
        return {"ids": ["p"], "reason": "符合方向", "reasons": {"p": "机器翻译"}}

    ctx = SimpleNamespace(config=cfg, llm=SimpleNamespace(complete_json=complete_json))
    paper = SimpleNamespace(paper_id="p", title="Translation", citation_count=1, authors=[], doi=None, year=2020)
    assert choose(ctx, [paper], 1) == [paper]
    assert len(calls) == 1 and calls[0]["focus"] == "机器翻译、语义解析"
    assert "direction" not in calls[0]["ranking"]["weights"]


def test_workbench_directions_are_choice_only():
    from pathlib import Path

    template = Path("src/scholartrace/reporting/templates/workbench.html.j2").read_text(encoding="utf8")
    assert 'name="focus"' not in template
    assert template.split('class="topics"')[1].split("</div>")[0].count('type="checkbox"') == 5
    assert "w_direction" not in template
    assert "focus:selectedFocus()" in template


def test_sample_preflight_preserves_formal_targets(tmp_path):
    job = dict(DATA, profile="autonomous", papers=4, minimum=15, cap=20, candidates=120)
    assert configure(job, tmp_path).run.selection.feasibility.probe_per_paper == 40
    opts = configure(dict(job, preflight="sample"), tmp_path).run.selection
    assert opts.feasibility.probe_per_paper == 4
    assert (opts.min_documents, opts.min_documents_per_paper, opts.fulltext_per_paper_cap) == (60, 15, 20)


def test_probe_totals_stay_separate(tmp_path):
    (tmp_path / "checkpoint.json").write_text(json.dumps({"state": {"stage": "representative_selection"}}))
    (tmp_path / "probe_progress.json").write_text(json.dumps({
        "one": {"valid_documents": 3, "probe_attempts": 4, "feasibility_status": "likely"},
        "two": {"error": 404}}))
    result = details(tmp_path)
    assert result["preview"] == dict(checked=2, eligible=1, attempts=4, valid=3)
    assert result["docs"] == 0
