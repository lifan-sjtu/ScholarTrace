"""配置加载测试：默认值、校验失败与摘要。"""

from __future__ import annotations

import pytest

from scholartrace.config import ConfigError, config_digest, load_config


def test_default_config_loads() -> None:
    config = load_config("configs/default.yaml")
    assert config.run.mode == "full"
    assert config.run.time_range.start_year == 2015
    assert config.run.time_range.end_year == 2026
    assert config.run.selection.representative_papers == 3
    assert config.run.budget.max_steps == 200


def test_wang_rui_config_loads() -> None:
    config = load_config("configs/wang_rui.yaml")
    assert config.target.name == "王瑞"
    assert config.target.english_name == "Rui Wang"


def test_unknown_source_rejected(tmp_path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("run:\n  sources: [openalex, magic]\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)


def test_reversed_time_range_rejected(tmp_path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("run:\n  time_range:\n    start_year: 2026\n    end_year: 2015\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad)


def test_missing_config_rejected(tmp_path) -> None:
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.yaml")


def test_config_digest_stable() -> None:
    digest = config_digest("configs/default.yaml")
    assert digest == config_digest("configs/default.yaml")
    assert len(digest) == 64
