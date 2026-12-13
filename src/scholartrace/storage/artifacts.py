"""运行产物目录读写：outputs/runs/<run_id>/ 是唯一事实来源。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _plain(payload: Any) -> Any:
    if hasattr(payload, "model_dump"):
        return payload.model_dump(mode="json")
    if isinstance(payload, dict):
        return {key: _plain(value) for key, value in payload.items()}
    if isinstance(payload, (list, tuple, set)):
        return [_plain(item) for item in payload]
    return payload


class RunStore:
    def __init__(self, root: str | Path, run_id: str) -> None:
        if not _RUN_ID.fullmatch(run_id or ""):
            raise ValueError(f"非法 run_id：{run_id!r}（只允许字母、数字、点、下划线、连字符）")
        self.root = Path(root)
        self.run_id = run_id
        self.run_dir = self.root / run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)

    def write_json(self, name: str, payload: Any) -> Path:
        path = self.run_dir / name
        path.write_text(json.dumps(_plain(payload), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def append_jsonl(self, name: str, payload: Any) -> Path:
        path = self.run_dir / name
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(_plain(payload), ensure_ascii=False) + "\n")
        return path

    def read_json(self, name: str) -> Any:
        return json.loads((self.run_dir / name).read_text(encoding="utf-8"))

    def exists(self, name: str) -> bool:
        return (self.run_dir / name).exists()

    def save_checkpoint(self, state: Any, budget: Any | None = None) -> Path:
        payload = {
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "state": _plain(state),
            "budget": _plain(budget) if budget is not None else None,
        }
        return self.write_json("checkpoint.json", payload)

    def load_checkpoint(self) -> dict[str, Any]:
        return self.read_json("checkpoint.json")

    def write_manifest(self, manifest: Any) -> Path:
        return self.write_json("run_manifest.json", manifest)
