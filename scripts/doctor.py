"""环境自检：解释器、依赖、可编辑安装、.env 与数据目录。

用法（任选其一）：
    D:\\software\\anaconda3\\envs\\py311\\python.exe scripts\\doctor.py
    python scripts\\doctor.py

任何一项 FAIL 都会以退出码 1 结束，方便在 PyCharm / CI 里直接看到。
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

REQUIRED = {
    "pydantic": "pydantic",
    "httpx": "httpx",
    "yaml": "PyYAML",
    "jinja2": "Jinja2",
    "fitz": "PyMuPDF",
    "lxml": "lxml",
    "dotenv": "python-dotenv",
    "pytest": "pytest",
}

ENV_KEYS = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL")


def _mask(value: str) -> str:
    if len(value) <= 8:
        return "***"
    return value[:4] + "..." + value[-4:]


def main() -> int:
    failures: list[str] = []
    print(f"Python : {sys.version.split()[0]}  ({sys.executable})")
    if sys.version_info[:2] != (3, 11):
        print("  ! 任务书要求 Python 3.11，当前不是；请切换解释器")
        failures.append("python-version")

    print("\n[依赖]")
    for module, dist in REQUIRED.items():
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", "?")
            print(f"  OK   {dist:14s} {version}")
        except Exception as exc:  # noqa: BLE001
            print(f"  FAIL {dist:14s} {exc}")
            failures.append(dist)

    print("\n[项目包]")
    try:
        import scholartrace

        path = Path(scholartrace.__file__).resolve()
        print(f"  OK   scholartrace @ {path}")
        if "src" not in path.parts:
            print("  ! 不是从 src/ 导入，可能装的是旧副本")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL scholartrace: {exc}")
        print("       修复：pip install -e . --no-deps --no-build-isolation")
        failures.append("scholartrace")

    print("\n[.env]")
    env_path = Path(".env")
    if not env_path.exists():
        print("  ! 缺少 .env（可复制 .env.example）；research --policy llm 需要它")
    else:
        values: dict[str, str] = {}
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip("'\"")
        for key in ENV_KEYS:
            value = values.get(key) or os.environ.get(key, "")
            if value:
                print(f"  OK   {key} = {_mask(value)}")
            else:
                print(f"  MISS {key}")
                failures.append(key)
        if values.get("LLM_BASE_URL", "").rstrip("/").endswith("/api/v1") is False:
            print("  ! LLM_BASE_URL 通常以 /api/v1 结尾（SJTU 网关）")

    print("\n[目录]")
    for name in ("configs/wang_rui.yaml", "data/pdfs", "outputs/runs"):
        path = Path(name)
        print(f"  {'OK  ' if path.exists() else 'MISS'} {name}")
        if not path.exists():
            failures.append(name)

    print("\n[配置加载]")
    try:
        from scholartrace.config import load_config

        cfg = load_config(Path("configs/wang_rui.yaml"))
        print(f"  OK   {cfg.target.name} / {cfg.target.english_name} / openalex_id={cfg.target.openalex_id}")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAIL 配置加载: {exc}")
        failures.append("config")

    print("\n[结论]")
    if failures:
        print(f"  {len(failures)} 项异常：{failures}")
        print("  见 README「快速开始」与「常见问题」")
        return 1
    print("  全部通过：可以用 scholarlytrace 命令或 python -m scholartrace.cli 运行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
