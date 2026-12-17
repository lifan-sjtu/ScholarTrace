"""用当前分类器重新判定某次运行的全部证据（不重新下载、不重新定位）。

用途：守卫/分类规则更新后，让历史 run 的证据标签与当前代码一致。
LLM 请求与原运行相同时命中 llm_cache.json，不会重复计费；提示词变化才会新增调用。

用法：
    python scripts/reclassify_run.py --run-id formal-29 [--config configs/wang_rui.yaml]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scholartrace.cli import _write_outputs  # noqa: E402
from scholartrace.config import load_config  # noqa: E402
from scholartrace.core.state import ResearchState  # noqa: E402
from scholartrace.llm.client import from_env  # noqa: E402
from scholartrace.llm.logged import LoggingLLM  # noqa: E402
from scholartrace.schemas import Evidence, RunManifest  # noqa: E402
from scholartrace.storage.artifacts import RunStore  # noqa: E402
from scholartrace.tools.builtin import default_registry  # noqa: E402
from scholartrace.tools.context import ToolContext  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--config", default="configs/wang_rui.yaml")
    parser.add_argument("--no-llm", action="store_true", help="只用规则分类")
    args = parser.parse_args()

    config = load_config(args.config)
    store = RunStore(config.run.output_root, args.run_id)
    checkpoint = store.load_checkpoint()
    state = ResearchState.model_validate(checkpoint["state"])
    context = ToolContext(config, store=store)
    context.llm = None if args.no_llm else LoggingLLM(from_env(settings=config.llm), store)
    registry = default_registry(context)
    changed = 0
    try:
        for index, evidence in enumerate(state.evidence):
            before = (list(evidence.citation_types), evidence.sentiment, evidence.included)
            evidence.reason = None  # 允许重新分类
            result = registry.execute("classify_citation", {"evidence_id": evidence.evidence_id}, state)
            if not result.ok:
                print(f"[skip] {evidence.evidence_id}: {result.error}")
                continue
            patch = result.data["updates"][0]["patch"]
            # 通过模型重新校验（枚举、offsets 等），不要直接 setattr 字符串。
            state.evidence[index] = Evidence.model_validate({**evidence.model_dump(mode="json"), **patch})
            updated = state.evidence[index]
            after = (list(updated.citation_types), updated.sentiment, updated.included)
            if before != after:
                changed += 1
                print(f"[changed] {evidence.evidence_id}: {before[1].value}/{before[2]} -> {after[1].value}/{after[2]}")
    finally:
        context.close()
    store.save_checkpoint(state, None)
    # 重建所有派生产物，避免 evidence.json 已更新而 claims/coverage/HTML 仍是旧结果。
    manifest = RunManifest.model_validate(store.read_json("run_manifest.json"))
    _write_outputs(store, state, manifest)
    print(f"[done] {args.run_id}: {len(state.evidence)} 条证据，{changed} 条标签变化")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
