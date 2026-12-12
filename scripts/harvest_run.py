"""收尾脚本：把一个被手动停止的 run 从 checkpoint 落盘为完整产物。

用途：长跑时若需要提前结束（预算/时间限制），先停掉进程，再执行：

    python scripts/harvest_run.py --config configs/wang_rui.yaml --run-id live-13-sjtu

它会：
1. 从 checkpoint.json 还原 ResearchState；
2. 调 _write_outputs 写出 documents/evidence/gaps/...、coverage、research_report.html；
3. 生成 dashboard.html；
4. 把 run_manifest.json 标记为 completed，stop_reason=manual_stop。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from scholartrace.cli import _write_outputs  # noqa: E402
from scholartrace.config import load_config  # noqa: E402
from scholartrace.core.state import ResearchState  # noqa: E402
from scholartrace.reporting import render_dashboard  # noqa: E402
from scholartrace.research.synthesis import ensure_claims  # noqa: E402,F401
from scholartrace.schemas import RunManifest  # noqa: E402
from scholartrace.storage import RunStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="从 checkpoint 收尾一个手动停止的 run")
    parser.add_argument("--config", default="configs/wang_rui.yaml")
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    checkpoint_path = store.run_dir / "checkpoint.json"
    if not checkpoint_path.exists():
        print(f"找不到 checkpoint：{checkpoint_path}", file=sys.stderr)
        return 2
    state = ResearchState.model_validate(store.load_checkpoint()["state"])
    manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
    manifest.status = "completed"
    manifest.stop_reason = state.stop_reason or "manual_stop"
    state.finished = True
    if not state.stop_reason:
        state.stop_reason = "manual_stop"
    _write_outputs(store, state, manifest)
    render_dashboard(store, generated_at=datetime.now().astimezone())
    print(f"已收尾：{store.run_dir}（{state.stop_reason}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
