"""Local-only research jobs and a small read model over the original artifacts."""
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from ..config import Config, load_config
from ..llm.client import LLMConfigError, from_env

FILES = {"coverage.json", "evidence.json", "scholar_verification.json", "team_audit.json", "research_report.html", "reviewed_report.html", "evidence.csv", "llm_audit.json", "decision_log.jsonl",
         "reflection.jsonl", "identity_trace.jsonl", "selection_decision.json", "publication_discovery.json"}
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,100}")


def read(folder, name):
    try:
        path = folder / name
        if path.resolve().parent != folder.resolve():
            return {}
        return json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        return {}


def recent(root):
    if not root.exists():
        return []
    dirs = [p for p in root.iterdir() if RUN_ID.fullmatch(p.name) and p.is_dir()
            and p.resolve().parent == root.resolve()
            and any((p / name).is_file() for name in ("checkpoint.json", "run_manifest.json"))]
    return sorted(dirs, key=lambda p: (p / "run_manifest.json").stat().st_mtime
                  if (p / "run_manifest.json").is_file() else p.stat().st_mtime, reverse=True)


def details(folder):
    manifest = read(folder, "run_manifest.json")
    checkpoint = read(folder, "checkpoint.json")
    state = checkpoint.get("state", {})
    audit = read(folder, "llm_audit.json")
    recall = read(folder, "recall.json")
    limited = sorted({source for row in recall.values() for source in ("openalex", "s2", "opencitations")
                      if "429" in str(row.get(source + "_status"))})
    passed = bool(audit.get("autonomy")) and audit.get("errors") == [] and all(audit["autonomy"].values())
    edges = state.get("candidate_citations", [])
    docs = {d["paper_id"] for d in state.get("documents", []) if d.get("parse_status") == "parsed"}
    rejected = set(audit.get("excluded", [])) if passed else set()
    quotes = [e for e in state.get("evidence", []) if e.get("verification_status") == "verified"
              and e["evidence_id"] not in rejected]
    papers = []
    for paper in state.get("representative_papers", []):
        links = {c["citation_id"]: c for c in edges if c["cited_paper_id"] == paper["paper_id"]}
        hits = [e for e in quotes if e["citation_id"] in links]
        used = {links[e["citation_id"]]["citing_paper_id"] for e in hits if e.get("adoption_verified")
                and e.get("included") and links[e["citation_id"]].get("team_relation") == "disjoint"}
        papers.append(dict(title=paper["title"], candidates=len(links), quotes=len(hits), adopted=len(used),
                           docs=len(docs & {c["citing_paper_id"] for c in links.values()})))
    decisions = state.get("decisions", [])
    status = manifest.get("status", "unknown")
    if manifest.get("stop_reason") == "dry_run":
        status = "dry"
    preview = None
    if state.get("stage") == "representative_selection" and not papers:
        rows = read(folder, "probe_progress.json").values()
        preview = dict(checked=len(rows), attempts=sum(r.get("probe_attempts", 0) for r in rows),
                       valid=sum(r.get("valid_documents", 0) for r in rows),
                       eligible=sum(r.get("feasibility_status") in {"feasible", "likely"} for r in rows))
    return dict(preview=preview, status=status, model=manifest.get("model"), created=manifest.get("created_at"),
                stage=state.get("stage"), limited=limited,
                calls=audit.get("calls", (checkpoint.get("budget") or {}).get("llm_calls")),
                reason=str(manifest.get("stop_reason") or "")[:500], papers=papers, steps=len(decisions),
                docs=len(docs), candidates=len(edges), quotes=len(quotes),
                audit="passed" if passed else "failed" if audit.get("errors") else "none",
                groups=len(audit.get("disjoint_adoption_byline_groups", [])) if passed else None,
                reflection=audit.get("reflection") if passed else None,
                people=len(state.get("verifications", [])),
                verified=sum(v.get("status") == "verified" for v in state.get("verifications", [])),
                gaps=len(state.get("gaps", [])), dashboard=bool(state),
                decisions=[dict(action=d["action"], reason=str(d.get("reason") or d.get("arguments", {}).get("reason") or "")[:350]) for d in decisions[-6:][::-1]],
                files=sorted(f for f in FILES if (folder / f).is_file() and (f != "reviewed_report.html" or passed)))


def configure(data, root):
    preset = "pure_llm" if data.get("profile") == "course" else "autonomous_p0"
    cfg = load_config(f"configs/{preset}.yaml").model_dump(mode="json")
    run = cfg["run"]
    sel = run["selection"]
    run["output_root"] = str(root.resolve())
    if data.get("profile") == "custom":
        name, institution, aid = (str(data.get(k, "")).strip() for k in ("name", "institution", "aid"))
        homepage = str(data.get("homepage", "")).strip()
        orcid = str(data.get("orcid", "")).strip().removeprefix("https://orcid.org/").upper()
        english = str(data.get("english", "")).strip()
        if not name or not (institution or aid or homepage or orcid) or max(map(len, (name, institution, english))) > 100:
            raise ValueError("请填姓名，并提供机构、ORCID、个人主页或 OpenAlex ID 中的至少一项")
        if homepage and (len(homepage) > 350 or not re.fullmatch(r"https?://[^\s/?#]+(?:[/?#]\S*)?", homepage)):
            raise ValueError("请使用完整的 http 或 https 主页链接")
        if orcid:
            if not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", orcid):
                raise ValueError("请检查 ORCID 格式")
            total = 0
            for digit in orcid.replace("-", "")[:-1]:
                total = 2 * (total + int(digit))
            if "0123456789X"[(12 - total % 11) % 11] != orcid[-1]:
                raise ValueError("ORCID 校验位不正确")
        if aid and not re.fullmatch(r"A\d{1,18}", aid):
            raise ValueError("OpenAlex ID 应以 A 开头，后接数字")
        cfg["target"] = dict(name=name, english_name=english or name, openalex_id=aid or None,
                             homepage=homepage or None, orcid=orcid or None,
                             affiliations=[institution] if institution else [])
        sel["target_work_ids"] = []
    elif data.get("profile") not in ("course", "autonomous"):
        raise ValueError("请选择研究对象")
    n, low, cap, candidates, start, end, calls = (int(data[k]) for k in
                                                 ("papers", "minimum", "cap", "candidates", "start", "end", "calls"))
    if not 1 <= n <= 20:
        raise ValueError("代表作篇数须为 1–20")
    if (data["profile"] == "course" and (n != 2 or not start <= 2020 <= end)):
        raise ValueError("课程样例固定两篇 2020 年代表作，年份范围须包含 2020")
    if not 1 <= low <= cap <= min(30, candidates) or not 10 <= calls <= (3000 if data["profile"] == "autonomous" else 1000):
        raise ValueError("请检查全文数、候选数和调用预算")
    if not 1800 <= start <= end <= 2100:
        raise ValueError("起始年份不能晚于结束年份")
    sources = data.get("sources", run["sources"])
    if not isinstance(sources, list) or not {"openalex", "semantic_scholar"} <= set(sources) <= {
            "openalex", "semantic_scholar", "opencitations", "arxiv"}:
        raise ValueError("自主调研需要 OpenAlex 与 Semantic Scholar")
    run["sources"] = list(dict.fromkeys(sources))
    focus = str(data.get("focus", "")).strip()
    if len(focus) > 300:
        raise ValueError("关注方向请控制在 300 字以内")
    cfg["target"]["research_direction"] = focus or None
    sel["candidate_strategy"] = data.get("strategy", sel["candidate_strategy"])
    keys = ("citations", "supply", "linked", "method")
    if preset != "pure_llm" and any("w_" + k in data for k in keys):
        sel["weights"] = {k: data.get("w_" + k) for k in keys}
    if preset != "pure_llm" and data.get("preflight") == "sample":
        sel["feasibility"]["probe_per_paper"] = 4
    sel["representative_rule"] = data.get("rule", "balanced")
    for label, field in (("steps", "max_steps"), ("searches", "max_search_calls")):
        amount = int(data.get(label, run["budget"][field]))
        if not 1 <= amount <= 5000:
            raise ValueError("步骤与检索预算须在 1–5000 之间")
        run["budget"][field] = amount
    run["time_range"] = dict(start_year=start, end_year=end)
    run["budget"]["max_llm_calls"] = calls
    sel.update(representative_papers=n, candidates_per_paper=candidates, min_documents=n*low,
               min_documents_per_paper=low, fulltext_checks_per_paper=cap, fulltext_per_paper_cap=cap,
               check_citing_ids=[], exclude_paper_ids=[])
    cfg["agent"].update(strict_llm=True, planning_mode="llm", candidate_snapshot=None)
    cfg["classification"]["mode"] = "llm"
    return Config.model_validate(cfg)


class Jobs:
    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.active = None
        self.errors = {}

    def launch(self, data):
        config = configure(data, self.root)
        dry = data.get("mode") == "dry"
        if not dry:
            if data.get("mode") != "live":
                raise ValueError("请选择运行方式")
            try:
                from_env(settings=config.llm)
            except LLMConfigError as exc:
                raise ValueError("请在 .env 中设置 LLM_MODEL 和 LLM_API_KEY 并重启服务") from exc
        with self.lock:
            if self.active:
                raise ValueError("已有任务运行中，请等待当前任务结束")
            key = ("check-" if dry else "web-") + datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
            self.active = key
            threading.Thread(target=self.run, args=(key, config, dry, data.get("reuse") == "on"), daemon=True).start()
            return key

    def run(self, key, config, dry, reuse=False):
        try:
            with TemporaryDirectory() as temp:
                path = Path(temp) / "input.yaml"
                path.write_text(yaml.safe_dump(config.model_dump(mode="json"), allow_unicode=True), encoding="utf8")
                cmd = [sys.executable, "-X", "utf8", "-m", "scholartrace.cli", "research",
                       "--config", str(path), "--run-id", key]
                if dry:
                    cmd.append("--dry-run")
                env = dict(os.environ, SCHOLARTRACE_REUSE_PDFS="1" if reuse else "0")
                if subprocess.run(cmd, check=False, env=env).returncode:
                    self.errors[key] = "调研未完成，请检查停止原因和服务窗口。"
                elif not dry:
                    audit = [sys.executable, "-X", "utf8", "scripts/audit_llm.py", str(self.root / key), "--autonomous"]
                    if not config.run.selection.target_work_ids:
                        audit.append("--unseeded")
                    if subprocess.run(audit, stdout=subprocess.DEVNULL, check=False).returncode:
                        self.errors[key] = "自主审计未通过，请核对审计文件和服务窗口。"
        except (OSError, ValueError):
            self.errors[key] = "任务无法启动或写入，请检查 Python 环境与目录权限。"
        finally:
            with self.lock:
                self.active = None
