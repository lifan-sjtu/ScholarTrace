"""抓取相关开源仓库的元数据与目录树，供离线研读。"""
from __future__ import annotations
import json, sys
from pathlib import Path
import httpx

REPOS = [
    "Future-House/paper-qa",
    "langchain-ai/open_deep_research",
    "AkariAsai/OpenScholar",
    "stanford-oval/storm",
    "grobidOrg/grobid",
    "allenai/scicite",
]
OUT = Path("data/repos")
OUT.mkdir(parents=True, exist_ok=True)

def main() -> int:
    with httpx.Client(timeout=30, headers={"User-Agent": "scholartrace-research"}) as client:
        for full in REPOS:
            name = full.split("/")[-1]
            try:
                repo = client.get(f"https://api.github.com/repos/{full}").json()
                branch = repo.get("default_branch", "main")
                commit = client.get(f"https://api.github.com/repos/{full}/commits/{branch}").json()
                tree = client.get(
                    f"https://api.github.com/repos/{full}/git/trees/{commit['sha']}?recursive=1"
                ).json()
            except Exception as exc:  # noqa: BLE001
                print(f"{name}: FAILED {exc}")
                continue
            payload = {
                "full_name": full,
                "license": (repo.get("license") or {}).get("spdx_id"),
                "stars": repo.get("stargazers_count"),
                "archived": repo.get("archived"),
                "default_branch": branch,
                "commit": commit["sha"],
                "commit_date": commit["commit"]["committer"]["date"],
                "pushed_at": repo.get("pushed_at"),
                "tree": [
                    {"path": item["path"], "size": item.get("size", 0), "type": item["type"]}
                    for item in tree.get("tree", [])
                    if item["type"] == "blob"
                ],
            }
            (OUT / f"{name}.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            py = [i["path"] for i in payload["tree"] if i["path"].endswith(".py")]
            print(f"{name}: {payload['license']} @ {commit['sha'][:8]} files={len(payload['tree'])} py={len(py)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
