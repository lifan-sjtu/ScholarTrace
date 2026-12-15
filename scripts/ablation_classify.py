"""分类器组件消融（C0–C4）：在同一冻结样本集上跑不同分类配置。

用法：
    python scripts/ablation_classify.py --samples data/evaluation/test_set_v1_samples.jsonl \
        --out outputs/ablation/classify-1 [--variants C0,C1,C2,C3,C4] [--no-llm]

变体定义（见 docs/third_review_response.md）：
    C0 纯规则（无守卫、无上下文）
    C1 规则 + 守卫
    C2 纯 LLM（无守卫、无上下文；模型失败不回退规则）
    C3 LLM + 守卫
    C4 LLM + 守卫 + 上下文补查（需要样本可回查全文）

每个变体都走真实的 classify_citation 工具路径（同一 prompt、同一守卫函数），
LLM 原始响应通过 LoggingLLM 缓存：C2/C3 请求完全相同，命中缓存不重复计费。
输出：predictions.jsonl、metrics.json、errors.jsonl、llm_responses.jsonl、manifest.json。
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scholartrace.config import Config  # noqa: E402
from scholartrace.llm.client import from_env  # noqa: E402
from scholartrace.llm.logged import LoggingLLM  # noqa: E402
from scholartrace.storage.artifacts import RunStore  # noqa: E402
from scholartrace.tools.builtin import default_registry  # noqa: E402
from scholartrace.tools.context import ToolContext  # noqa: E402

ADOPTION_TYPES = {"method_adoption", "method_extension", "dataset_reuse", "code_reuse"}
SENTIMENT_CLASSES = ("positive", "neutral", "negative", "mixed")


@dataclass(frozen=True)
class Variant:
    code: str
    mode: str
    use_guards: bool
    use_context: bool
    expand_context: bool
    description: str


VARIANTS: dict[str, Variant] = {
    "C0": Variant("C0", "rule", False, False, False, "纯规则：无守卫、无上下文"),
    "C1": Variant("C1", "rule", True, False, False, "规则 + 守卫"),
    "C2": Variant("C2", "llm", False, False, False, "纯 LLM：无守卫、无上下文，失败不回退规则"),
    "C3": Variant("C3", "llm", True, False, False, "LLM + 守卫"),
    "C4": Variant("C4", "llm", True, True, True, "LLM + 守卫 + 上下文补查"),
}


def _config(variant: Variant) -> Config:
    return Config.model_validate(
        {
            "run": {},
            "target": {"name": "王瑞", "english_name": "Rui Wang"},
            "classification": {
                "mode": variant.mode,
                "use_guards": variant.use_guards,
                "use_context": variant.use_context,
                "expand_context": variant.expand_context,
            },
        }
    )


def _state(sample: dict[str, Any]) -> Any:
    """用历史运行的真实位置（document/page/offsets/local_path）重建证据。"""

    from scholartrace.core.state import ResearchState

    traceable = bool(sample.get("traceable") and sample.get("local_path"))
    payload: dict[str, Any] = {
        "run_id": f"ablation-{sample['sample_id']}",
        "evidence": [
            {
                "evidence_id": sample["evidence_id"],
                "citation_id": f"cit-{sample['sample_id']}",
                "document_id": sample.get("document_id") if traceable else None,
                "quote": sample["quote"],
                "context": sample.get("context") or None,
                "section": sample.get("section"),
                "page": sample.get("page") if traceable else None,
                "offsets": sample.get("offsets") if traceable else None,
                "verification_status": "verified" if sample.get("verified") else "not_checked",
            }
        ],
        "representative_papers": [
            {"paper_id": "target", "title": sample.get("target_title") or "target", "year": 2020}
        ],
        "candidate_citations": [
            {
                "citation_id": f"cit-{sample['sample_id']}",
                "cited_paper_id": "target",
                "citing_paper_id": "citer",
                "source": "openalex",
            }
        ],
        "documents": [],
    }
    if traceable:
        payload["documents"] = [
            {
                "document_id": sample["document_id"],
                "paper_id": "citer",
                "local_path": sample["local_path"],
                "parse_status": "parsed",
            }
        ]
    return ResearchState.model_validate(payload)


def _run_variant(variant: Variant, samples: list[dict[str, Any]], out_dir: Path, use_llm: bool) -> dict[str, Any]:
    config = _config(variant)
    store = RunStore(out_dir.parent, out_dir.name)
    # 所有变体共享同一个原始响应缓存目录：C2/C3 请求完全相同，C3 不应重复计费。
    llm_store = RunStore(out_dir.parent, "llm_cache")
    responses_before = _count_lines(llm_store.run_dir / "llm_responses.jsonl")
    context = ToolContext(config, store=store)
    llm = None
    if use_llm and variant.mode != "rule":
        llm = LoggingLLM(from_env(settings=config.llm), llm_store)
    context.llm = llm
    registry = default_registry(context)
    predictions = []
    started = time.monotonic()
    try:
        for sample in samples:
            state = _state(sample)
            result = registry.execute("classify_citation", {"evidence_id": sample["evidence_id"]}, state)
            patch = (result.data or {}).get("updates", [{}])[0].get("patch", {}) if result.ok else {}
            predictions.append(
                {
                    "sample_id": sample["sample_id"],
                    "variant": variant.code,
                    "ok": result.ok,
                    "error": result.error,
                    "citation_types": patch.get("citation_types", []),
                    "sentiment": patch.get("sentiment"),
                    "included": patch.get("included", False),
                    "adopted": (result.data or {}).get("adopted"),
                    "evaluation_kind": patch.get("evaluation_kind"),
                    "guards_triggered": (result.data or {}).get("guards_triggered", []),
                    "context_expanded": (result.data or {}).get("context_expanded", False),
                    "reason": patch.get("reason"),
                    "label_role": sample["label_role"],
                    "label_sentiment": sample["label_sentiment"],
                    "label_target_match": sample["label_target_match"],
                    "verified": sample.get("verified", False),
                }
            )
    finally:
        context.close()
    wall = time.monotonic() - started
    responses = []
    response_path = llm_store.run_dir / "llm_responses.jsonl"
    if response_path.exists():
        responses = [
            json.loads(line)
            for line in response_path.read_text(encoding="utf-8").splitlines()[responses_before:]
            if line.strip()
        ]
    (out_dir / "predictions.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in predictions), encoding="utf-8"
    )
    errors = [item for item in predictions if not item["ok"]]
    (out_dir / "errors.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in errors), encoding="utf-8"
    )
    metrics = compute_metrics(predictions)
    metrics["cost"] = {
        "llm_logical_calls": len(responses),
        "llm_cache_hits": sum(1 for item in responses if item.get("cache_hit")),
        "llm_actual_calls": sum(1 for item in responses if not item.get("cache_hit")),
        "llm_failures": sum(1 for item in responses if item.get("error")),
        "wall_seconds": round(wall, 2),
        "context_expanded_samples": sum(1 for item in predictions if item["context_expanded"]),
    }
    (out_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "config.json").write_text(json.dumps(config.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
    return metrics


def _count_lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def _prf(true_positive: int, predicted: int, gold: int) -> dict[str, float | None]:
    precision = true_positive / predicted if predicted else None
    recall = true_positive / gold if gold else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall > 0
        else None
    )
    return {"precision": _round(precision), "recall": _round(recall), "f1": _round(f1), "support": gold}


def _round(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def _role(prediction: dict[str, Any]) -> str:
    types = set(prediction.get("citation_types") or [])
    if types & ADOPTION_TYPES:
        return "adoption"
    if "comparison" in types:
        return "comparison"
    if "criticism" in types:
        return "criticism"
    if not types:
        return "uncertain"
    return "background"


def compute_metrics(predictions: list[dict[str, Any]]) -> dict[str, Any]:
    """用途与倾向分别计算；不确定标签单独计数，不静默丢弃。"""

    role_gold = [item for item in predictions if item["label_role"] != "uncertain"]
    role_correct = sum(1 for item in role_gold if _role(item) == item["label_role"])
    adoption_gold = [item for item in predictions if item["label_role"] == "adoption"]
    adoption_pred = [item for item in predictions if _role(item) == "adoption"]
    adoption_tp = [item for item in adoption_pred if item["label_role"] == "adoption"]
    sentiment_gold = [item for item in predictions if item["label_sentiment"] in SENTIMENT_CLASSES]
    sentiment_correct = sum(1 for item in sentiment_gold if item["sentiment"] == item["label_sentiment"])
    per_class: dict[str, dict[str, Any]] = {}
    for cls in SENTIMENT_CLASSES:
        tp = sum(1 for item in sentiment_gold if item["sentiment"] == cls and item["label_sentiment"] == cls)
        per_class[cls] = _prf(tp, sum(1 for item in sentiment_gold if item["sentiment"] == cls),
                              sum(1 for item in sentiment_gold if item["label_sentiment"] == cls))
    f1s = [item["f1"] for item in per_class.values() if item["f1"] is not None]
    confusion: dict[str, dict[str, int]] = {}
    for item in sentiment_gold:
        confusion.setdefault(item["label_sentiment"], {})
        confusion[item["label_sentiment"]][item["sentiment"] or "unknown"] = (
            confusion[item["label_sentiment"]].get(item["sentiment"] or "unknown", 0) + 1
        )
    # 纳入决策：只在“目标匹配=yes 且 sentiment 非 uncertain”的样本上评估，
    # 系统对未核验样本永远不纳入，所以 gold 同样要求 verified。
    decision_gold = [
        item
        for item in predictions
        if item["label_target_match"] == "yes"
        and (item["label_role"] == "adoption" or item["label_sentiment"] == "positive")
        and item["verified"]
    ]
    decision_pred = [item for item in predictions if item["included"]]
    decision_tp = [item for item in decision_pred if item in decision_gold]
    return {
        "total": len(predictions),
        "failed": sum(1 for item in predictions if not item["ok"]),
        "role_accuracy": _round(role_correct / len(role_gold)) if role_gold else None,
        "role_evaluated": len(role_gold),
        "role_uncertain_excluded": len(predictions) - len(role_gold),
        "adoption": _prf(len(adoption_tp), len(adoption_pred), len(adoption_gold)),
        "sentiment_accuracy": _round(sentiment_correct / len(sentiment_gold)) if sentiment_gold else None,
        "sentiment_evaluated": len(sentiment_gold),
        "sentiment_uncertain_excluded": len(predictions) - len(sentiment_gold),
        "sentiment_macro_f1": _round(sum(f1s) / len(f1s)) if f1s else None,
        "sentiment_per_class": per_class,
        "sentiment_confusion": confusion,
        "included": {
            **_prf(len(decision_tp), len(decision_pred), len(decision_gold)),
            "predicted_included": len(decision_pred),
            "note": "gold_included = 目标匹配且(采用或正面)且已核验；未核验样本系统永不纳入",
        },
    }


def paired_bootstrap(
    base: list[dict[str, Any]], other: list[dict[str, Any]], *, seed: int = 42, rounds: int = 1000
) -> dict[str, Any]:
    """按样本配对 bootstrap，给出“other − base”的 sentiment 准确率差区间。"""

    base_by_id = {item["sample_id"]: item for item in base}
    pairs = [
        (base_by_id[item["sample_id"]], item)
        for item in other
        if item["sample_id"] in base_by_id
        and item["label_sentiment"] in SENTIMENT_CLASSES
        and item["label_sentiment"] == base_by_id[item["sample_id"]]["label_sentiment"]
    ]
    if not pairs:
        return {"note": "无配对样本"}
    rng = random.Random(seed)
    deltas = []
    for _ in range(rounds):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        b = sum(1 for x, _ in sample if x["sentiment"] == x["label_sentiment"]) / len(sample)
        o = sum(1 for _, y in sample if y["sentiment"] == y["label_sentiment"]) / len(sample)
        deltas.append(o - b)
    deltas.sort()
    return {
        "pairs": len(pairs),
        "delta_accuracy": _round(
            sum(1 for x, y in pairs if y["sentiment"] == y["label_sentiment"]) / len(pairs)
            - sum(1 for x, y in pairs if x["sentiment"] == x["label_sentiment"]) / len(pairs)
        ),
        "ci95": [_round(deltas[int(0.025 * rounds)]), _round(deltas[int(0.975 * rounds) - 1])],
        "rounds": rounds,
        "seed": seed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--variants", default="C0,C1,C2,C3,C4")
    parser.add_argument("--no-llm", action="store_true", help="跳过需要模型的变体")
    args = parser.parse_args()

    samples = [
        json.loads(line)
        for line in (ROOT / args.samples).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    out_root = ROOT / args.out
    out_root.mkdir(parents=True, exist_ok=True)
    codes = [code.strip() for code in args.variants.split(",") if code.strip()]
    summary: dict[str, Any] = {"variants": {}, "samples": args.samples, "total": len(samples)}
    all_predictions: dict[str, list[dict[str, Any]]] = {}
    for code in codes:
        variant = VARIANTS[code]
        if args.no_llm and variant.mode != "rule":
            print(f"[skip] {code} 需要 LLM")
            continue
        print(f"[run] {code}: {variant.description}")
        out_dir = out_root / code
        metrics = _run_variant(variant, samples, out_dir, use_llm=not args.no_llm)
        summary["variants"][code] = metrics
        all_predictions[code] = [
            json.loads(line)
            for line in (out_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        print(
            f"       role_acc={metrics['role_accuracy']} sentiment_acc={metrics['sentiment_accuracy']} "
            f"macro_f1={metrics['sentiment_macro_f1']} included_f1={metrics['included']['f1']} "
            f"llm={metrics['cost']['llm_actual_calls']} calls (cache {metrics['cost']['llm_cache_hits']})"
        )
    comparisons = {}
    for base, other in (("C0", "C1"), ("C0", "C2"), ("C2", "C3"), ("C3", "C4")):
        if base in all_predictions and other in all_predictions:
            comparisons[f"{other}-{base}"] = paired_bootstrap(all_predictions[base], all_predictions[other])
    summary["paired_bootstrap_sentiment_accuracy"] = comparisons
    manifest = {
        "experiment": "classifier_ablation",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "samples": args.samples,
        "variants": {code: VARIANTS[code].__dict__ for code in summary["variants"]},
        "git_commit": _git_commit(),
        "label_source": sorted({item["label_source"] for item in samples}),
        "notes": "AI 盲审标注，不是人工 gold；结果只用于组件行为诊断，不作为正式准确率结论。",
    }
    (out_root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_root / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary.get("paired_bootstrap_sentiment_accuracy"), ensure_ascii=False, indent=2))
    return 0


def _git_commit() -> str | None:
    import subprocess

    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    raise SystemExit(main())
