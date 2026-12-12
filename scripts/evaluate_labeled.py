"""评估标注集上的 adoption 与 sentiment 指标。

用法：
    python scripts/evaluate_labeled.py data/evaluation/citation_evidence_labeled.jsonl
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    rows = [json.loads(line) for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines() if line.strip()]
    machine_positive = [row for row in rows if row.get("machine_included")]
    human_positive = [row for row in rows if row.get("adoption_label")]
    true_positive = [row for row in rows if row.get("machine_included") and row.get("adoption_label")]
    precision = len(true_positive) / len(machine_positive) if machine_positive else None
    recall = len(true_positive) / len(human_positive) if human_positive else None
    sentiment_correct = sum(
        1 for row in rows
        if str(row.get("machine_sentiment")) == str(row.get("sentiment_label"))
    )
    result = {
        "total": len(rows),
        "adoption_precision": round(precision, 4) if precision is not None else None,
        "adoption_recall": round(recall, 4) if recall is not None else None,
        "sentiment_accuracy": round(sentiment_correct / len(rows), 4) if rows else None,
        "positive_examples": len(human_positive),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
