"""评估标注集上的 adoption 与 sentiment 指标。

用法：
    python scripts/evaluate_labeled.py data/evaluation/citation_evidence_labeled.jsonl

默认只统计 label_source == "human" 的人工标注；加 --include-prelabel 时
同时报告 AI 预标注（label_source == "ai_prelabel"）的指标。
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
    include_prelabel = "--include-prelabel" in sys.argv
    if len(args) != 1:
        print(__doc__)
        return 2
    rows = [json.loads(line) for line in Path(args[0]).read_text(encoding="utf-8").splitlines() if line.strip()]
    human = [row for row in rows if row.get("label_source", "human") == "human"]
    prelabel = [row for row in rows if row.get("label_source") == "ai_prelabel"]
    result = {"human": metrics(human)}
    if include_prelabel:
        result["ai_prelabel"] = metrics(prelabel)
        result["all"] = metrics(rows)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
