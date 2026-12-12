"""评估标注集上的 adoption 与 sentiment 指标。

用法：
    python scripts/evaluate_labeled.py data/evaluation/citation_evidence_labeled.jsonl

默认统计 label_source 为 human / ai_review 的标注；这些是 AI 复核结果，
不是严格意义上的人工 gold label。加 --human-only 时只统计人工标注。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def metrics(rows: list[dict]) -> dict:
    machine_positive = [row for row in rows if row.get("machine_included")]
    human_positive = [row for row in rows if row.get("adoption_label")]
    true_positive = [row for row in rows if row.get("machine_included") and row.get("adoption_label")]
    precision = len(true_positive) / len(machine_positive) if machine_positive else None
    recall = len(true_positive) / len(human_positive) if human_positive else None
    sentiment_correct = sum(
        1 for row in rows
        if str(row.get("machine_sentiment")) == str(row.get("sentiment_label"))
    )
    return {
        "total": len(rows),
        "adoption_precision": round(precision, 4) if precision is not None else None,
        "adoption_recall": round(recall, 4) if recall is not None else None,
        "sentiment_accuracy": round(sentiment_correct / len(rows), 4) if rows else None,
        "positive_examples": len(human_positive),
    }


def main() -> int:
    args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
    human_only = "--human-only" in sys.argv
    if len(args) != 1:
        print(__doc__)
        return 2
    rows = [json.loads(line) for line in Path(args[0]).read_text(encoding="utf-8").splitlines() if line.strip()]
    human = [row for row in rows if row.get("label_source", "human") == "human"]
    reviewed = [row for row in rows if row.get("label_source") in {"human", "ai_review"}]
    result = {"reviewed": metrics(reviewed)}
    by_run: dict[str, dict] = {}
    for row in reviewed:
        by_run.setdefault(str(row.get("run_id")), []).append(row)
    result["by_run"] = {run_id: metrics(items) for run_id, items in sorted(by_run.items())}
    if human_only:
        result["human_only"] = metrics(human)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
