"""规则组件行为诊断（R0–R6）：不调用模型，观察各守卫组件的行为影响。

用法：
    python scripts/rule_diagnosis.py --samples data/evaluation/test_set_v1_samples.jsonl \
        --out outputs/ablation/rule-diagnosis-1

R0–R3 逐步引入组件，R4–R6 逐个移除组件（见 docs/third_review_response.md）。
输出 sample_level.csv（每条样本在每个 R 下的预测与触发守卫）、metrics.json、
transitions.jsonl（相邻 R 之间预测发生变化的样本及原因）。
使用 AI 标注时只报告行为差异与一致率，不称为独立准确率。
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from ablation_classify import compute_metrics  # noqa: E402

from scholartrace.research.classify import classify_quote  # noqa: E402
from scholartrace.research.guards import GuardSwitches, apply_guards  # noqa: E402

# (词表, 正面守卫, 主语判断, 其他守卫)
RULES: dict[str, tuple[bool, bool, bool, bool]] = {
    "R0": (True, False, False, False),
    "R1": (True, True, False, False),
    "R2": (True, False, True, False),
    "R3": (True, True, True, True),
    "R4": (True, False, True, True),
    "R5": (True, True, False, True),
    "R6": (True, True, True, False),
}
ORDER = ["R0", "R1", "R2", "R3", "R4", "R5", "R6"]


def predict(sample: dict[str, Any], code: str) -> dict[str, Any]:
    lexicon, positive, subject, other = RULES[code]
    types, sentiment, reason = classify_quote(sample["quote"])
    outcome = apply_guards(
        sample["quote"],
        types,
        sentiment,
        reason,
        section=sample.get("section"),
        target_title=sample.get("target_title") or "",
        verified=bool(sample.get("verified")),
        switches=GuardSwitches(positive=positive, subject=subject, other=other),
    )
    return {
        "sample_id": sample["sample_id"],
        "variant": code,
        "ok": True,
        "citation_types": [item.value for item in outcome.types],
        "sentiment": outcome.sentiment.value,
        "included": outcome.included,
        "adopted": outcome.adopted,
        "evaluation_kind": outcome.evaluation_kind,
        "guards_triggered": outcome.triggered,
        "reason": outcome.reason,
        "label_role": sample["label_role"],
        "label_sentiment": sample["label_sentiment"],
        "label_target_match": sample["label_target_match"],
        "verified": bool(sample.get("verified")),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--samples", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    samples = [
        json.loads(line)
        for line in (ROOT / args.samples).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    out_dir = ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    by_code = {code: [predict(sample, code) for sample in samples] for code in ORDER}

    with (out_dir / "sample_level.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "sample_id", "quote", "label_role", "label_sentiment", "label_target_match",
                "variant", "citation_types", "sentiment", "included", "adopted",
                "guards_triggered", "reason",
            ]
        )
        for sample, *rest in zip(samples, *[by_code[code] for code in ORDER], strict=True):
            for item in rest:
                writer.writerow(
                    [
                        sample["sample_id"], sample["quote"], sample["label_role"],
                        sample["label_sentiment"], sample["label_target_match"], item["variant"],
                        "|".join(item["citation_types"]), item["sentiment"], item["included"],
                        item["adopted"], "|".join(item["guards_triggered"]), item["reason"],
                    ]
                )

    transitions = []
    for before, after in zip(ORDER, ORDER[1:], strict=False):
        for x, y in zip(by_code[before], by_code[after], strict=True):
            if (x["sentiment"], x["adopted"], x["included"]) != (y["sentiment"], y["adopted"], y["included"]):
                transitions.append(
                    {
                        "from": before,
                        "to": after,
                        "sample_id": x["sample_id"],
                        "label_role": x["label_role"],
                        "label_sentiment": x["label_sentiment"],
                        "before": {k: x[k] for k in ("sentiment", "adopted", "included", "guards_triggered")},
                        "after": {k: y[k] for k in ("sentiment", "adopted", "included", "guards_triggered")},
                    }
                )
    (out_dir / "transitions.jsonl").write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in transitions), encoding="utf-8"
    )
    metrics = {code: compute_metrics(items) for code, items in by_code.items()}
    for code in ORDER:
        metrics[code]["transition_counts"] = {
            after: sum(1 for item in transitions if item["from"] == code and item["to"] == after)
            for after in ORDER
            if after != code
        }
    summary = {
        "experiment": "rule_guard_diagnosis",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "samples": args.samples,
        "rules": {code: dict(zip(("lexicon", "positive", "subject", "other"), RULES[code], strict=True)) for code in ORDER},
        "metrics": metrics,
        "label_source": sorted({item["label_source"] for item in samples}),
        "notes": "AI 盲审标注上的行为诊断，不是独立准确率；无模型调用。",
    }
    (out_dir / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    for code in ORDER:
        item = metrics[code]
        print(
            f"{code}: role_acc={item['role_accuracy']} sentiment_acc={item['sentiment_accuracy']} "
            f"included_p={item['included']['precision']} included_r={item['included']['recall']} "
            f"adopted_pred={item['adoption']['support']}"
        )
    print(f"transitions: {len(transitions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
