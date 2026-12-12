"""按需下载仓库源码文件到 data/repos/<repo>/...（限流内、可重跑）。"""
from __future__ import annotations
import json, sys
from pathlib import Path
import httpx

FILES = {
    "paper-qa": [
        "src/paperqa/agents/main.py",
        "src/paperqa/agents/tools.py",
        "src/paperqa/agents/search.py",
        "src/paperqa/agents/models.py",
        "src/paperqa/docs.py",
    ],
    "open_deep_research": [
        "src/open_deep_research/deep_researcher.py",
        "src/open_deep_research/state.py",
        "src/open_deep_research/prompts.py",
        "src/open_deep_research/configuration.py",
    ],
    "OpenScholar": ["src/open_scholar.py"],
    "storm": [
        "knowledge_storm/storm_wiki/modules/storm_dataclass.py",
        "knowledge_storm/storm_wiki/modules/retriever.py",
        "knowledge_storm/storm_wiki/modules/knowledge_curation.py",
        "knowledge_storm/storm_wiki/modules/outline_generation.py",
        "knowledge_storm/storm_wiki/modules/article_generation.py",
        "knowledge_storm/collaborative_storm/modules/co_storm_agents.py",
    ],
    "scicite": [
        "scicite/compute_features.py",
        "scicite/constants.py",
        "scicite/data.py",
        "scicite/resources/lexicons.py",
    ],
    "grobid": ["README.md"],
}
OUT = Path("data/repos")

def main() -> int:
    with httpx.Client(timeout=40, headers={"User-Agent": "scholartrace-research"}) as client:
        for repo, paths in FILES.items():
            meta = json.loads((OUT / f"{repo}.json").read_text(encoding="utf-8"))
            sha = meta["commit"]
            for path in paths:
                url = f"https://raw.githubusercontent.com/{meta['full_name']}/{sha}/{path}"
                resp = client.get(url)
                if resp.status_code != 200:
                    print(f"FAIL {repo}/{path} {resp.status_code}")
                    continue
                dest = OUT / repo / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(resp.text, encoding="utf-8")
                print(f"ok {repo}/{path} {len(resp.text)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
