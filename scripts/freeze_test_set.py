"""把标注表冻结成消融实验样本文件（带上下文、章节、核验状态与哈希）。

用法：
    python scripts/freeze_test_set.py data/evaluation/test_set_v1.csv \
        --out data/evaluation/test_set_v1_samples.jsonl --version test_set_v1

样本按 run_id/evidence_id 回查 outputs/runs/<run>/evidence.json；回查不到的
样本 context/section 留空并标记 traceable=false，报告中必须说明。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _git_commit() -> str | None:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except Exception:  # noqa: BLE001
        return None


def _load_evidence_index() -> dict[tuple[str, str], dict]:
    """回查历史运行的 evidence.json / documents.json，补上下文与全文位置。"""

    index: dict[tuple[str, str], dict] = {}
    for run_dir in sorted((ROOT / "outputs" / "runs").glob("*")):
        path = run_dir / "evidence.json"
        if not path.exists():
            continue
        try:
            items = json.loads(path.read_text(encoding="utf-8"))
            docs = json.loads((run_dir / "documents.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        local_paths = {doc["document_id"]: doc.get("local_path") for doc in docs if isinstance(doc, dict)}
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and item.get("evidence_id"):
                item = dict(item)
                item["local_path"] = local_paths.get(item.get("document_id") or "")
                index[(run_dir.name, str(item["evidence_id"]))] = item
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels")
    parser.add_argument("--out", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()

    label_path = ROOT / args.labels
    digest = hashlib.sha256(label_path.read_bytes()).hexdigest()
    index = _load_evidence_index()
    rows = list(csv.DictReader(label_path.open(encoding="utf-8-sig")))
    out_rows = []
    traceable = 0
    for row in rows:
        evidence = index.get((row["run_id"], row["evidence_id"]), {})
        if evidence:
            traceable += 1
        locator = ""
        if evidence:
            parts = [f"outputs/runs/{row['run_id']}/evidence.json#{row['evidence_id']}"]
            if evidence.get("page"):
                parts.append(f"p.{evidence['page']}")
            if evidence.get("offsets"):
                parts.append(f"offsets={evidence['offsets']}")
            locator = " ".join(parts)
        out_rows.append(
            {
                "sample_id": row["sample_id"],
                "run_id": row["run_id"],
                "evidence_id": row["evidence_id"],
                "quote": row["quote"],
                "target_title": row.get("target_title") or "",
                "context": evidence.get("context") or "",
                "section": evidence.get("section"),
                "verified": evidence.get("verification_status") == "verified",
                "document_id": evidence.get("document_id"),
                "page": evidence.get("page"),
                "offsets": evidence.get("offsets"),
                "local_path": evidence.get("local_path"),
                "traceable": bool(evidence),
                "source_locator": locator,
                "label_role": row["citation_role"],
                "label_sentiment": row["sentiment"],
                "label_target_match": row["target_match"],
                "label_context_sufficient": row["context_sufficient"],
                "annotation_reason": row["annotation_reason"],
                "annotator_id": row["annotator_id"],
                "label_source": row["label_source"],
            }
        )
    out_path = ROOT / args.out
    out_path.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in out_rows),
        encoding="utf-8",
    )
    manifest = {
        "dataset": "ScholarTrace frozen citation classification test set",
        "version": args.version,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "label_file": args.labels,
        "label_sha256": digest,
        "samples_file": args.out,
        "samples_sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
        "total": len(out_rows),
        "traceable_to_evidence": traceable,
        "label_source": sorted({item["label_source"] for item in out_rows}),
        "annotators": sorted({item["annotator_id"] for item in out_rows}),
        "role_support": _support(out_rows, "label_role"),
        "sentiment_support": _support(out_rows, "label_sentiment"),
        "target_match_support": _support(out_rows, "label_target_match"),
        "git_commit": _git_commit(),
        "notes": "AI 盲审标注（标注时未查看系统预测），不是人工 gold；只用于开发诊断与消融对照。",
    }
    manifest_path = out_path.with_suffix(".manifest.json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


def _support(rows: list[dict], key: str) -> dict[str, int]:
    support: dict[str, int] = {}
    for row in rows:
        support[str(row[key])] = support.get(str(row[key]), 0) + 1
    return dict(sorted(support.items()))


if __name__ == "__main__":
    sys.exit(main())
