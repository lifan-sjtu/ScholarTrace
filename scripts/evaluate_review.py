"""从 human_review.json 计算纳入证据的 precision / recall。

用法：
    python scripts/evaluate_review.py outputs/runs/formal-11/human_review.json

口径：
- 机器纳入 = human_review.items[].machine_included == true
- 真正应纳入 = human_verdict in {confirmed_inclusion, false_negative}
- 正确纳入 = confirmed_inclusion
- precision = confirmed_inclusion / machine_included
- recall = confirmed_inclusion / (confirmed_inclusion + false_negative)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def evaluate(path: Path) -> dict:
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") or []
    machine_included = [item for item in items if item.get("machine_included")]
    confirmed = [item for item in items if item.get("human_verdict") == "confirmed_inclusion"]
    rejected = [item for item in items if item.get("human_verdict") == "incorrect_inclusion"]
    uncertain = [
        item
        for item in items
        if item.get("human_verdict") in {"uncertain", "uncertain_inclusion"}
    ]
    false_negative = [item for item in items if item.get("human_verdict") == "false_negative"]
    precision = len(confirmed) / len(machine_included) if machine_included else None
    recall = len(confirmed) / (len(confirmed) + len(false_negative)) if (confirmed or false_negative) else None
    return {
        "run_id": payload.get("run_id"),
        "total": len(items),
        "machine_included": len(machine_included),
        "confirmed_inclusion": len(confirmed),
        "rejected_inclusion": len(rejected),
        "uncertain_inclusion": len(uncertain),
        "false_negative": len(false_negative),
        "precision": round(precision, 4) if precision is not None else None,
        "recall": round(recall, 4) if recall is not None else None,
    }


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    path = Path(sys.argv[1])
    result = evaluate(path)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
