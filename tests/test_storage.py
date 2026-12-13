"""RunStore 路径安全测试。"""

from __future__ import annotations

import pytest

from scholartrace.storage.artifacts import RunStore


def test_run_store_rejects_path_traversal() -> None:
    with pytest.raises(ValueError):
        RunStore("outputs/runs", "../escape")


def test_run_store_accepts_normal_id(tmp_path) -> None:
    store = RunStore(tmp_path, "formal-19")
    assert store.run_dir.name == "formal-19"
