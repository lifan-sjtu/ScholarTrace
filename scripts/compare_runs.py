"""对比多个运行目录的关键指标，输出 Markdown 表格（评测对照实验用）。

用法：
    python scripts/compare_runs.py outputs/runs/baseline-wangrui outputs/runs/live-14-sjtu
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def load(path: Path) -> dict:
    checkpoint = path / "checkpoint.json"
    state = json.loads(checkpoint.read_text(encoding="utf-8"))["state"] if checkpoint.exists() else {}
    return {
        "run": path.name,
        "finished": state.get("finished"),
        "stop": state.get("stop_reason") or "",
        "docs": len(state.get("documents") or []),
        "evidence": len(state.get("evidence") or []),
        "classified": sum(1 for e in state.get("evidence") or [] if e.get("citation_types")),
        "included": sum(1 for e in state.get("evidence") or [] if e.get("included")),
        "gaps": len(state.get("gaps") or []),
        "claims": len(state.get("claims") or []),
        "verified_scholars": sum(
            1 for v in state.get("verifications") or [] if v.get("status") == "verified"
        ),
    }


def main(paths: list[str]) -> None:
    rows = [load(Path(p)) for p in paths]
    columns = ["run", "finished", "docs", "evidence", "classified", "included", "gaps", "claims", "verified_scholars", "stop"]
    print("| " + " | ".join(columns) + " |")
    print("|" + "|".join(["---"] * len(columns)) + "|")
    for row in rows:
        print("| " + " | ".join(str(row[c]) for c in columns) + " |")


if __name__ == "__main__":
    main(sys.argv[1:] or ["outputs/runs"])
