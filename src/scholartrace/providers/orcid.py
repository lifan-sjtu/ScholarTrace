"""ORCID 公共 API 客户端。

用途：作者身份核验（TASK.md §5）——ORCID 记录里的任职单位是独立于学术库的第二来源，
姓名 + 任职单位同时匹配时才能把 identity_status 置为 verified。
文档：https://pub.orcid.org/v3.0/
"""

from __future__ import annotations

from typing import Any

from .http import HttpClient

ORCID_BASE = "https://pub.orcid.org/v3.0"


class OrcidClient:
    def __init__(self, http: HttpClient | None = None) -> None:
        self._http = http or HttpClient(base_url=ORCID_BASE, headers={"Accept": "application/json"})

    def close(self) -> None:
        self._http.close()

    def work_dois(self, orcid: str) -> list[str]:
        data = self._http.get_json(f"/{orcid}/works")
        return list(dict.fromkeys(
            row["external-id-value"].lower().strip()
            for group in data.get("group", [])
            for row in (group.get("external-ids") or {}).get("external-id", [])
            if row.get("external-id-type") == "doi" and row.get("external-id-value")
            and row.get("external-id-relationship", "self") == "self"
        ))

    def fetch_record(self, orcid: str) -> dict[str, Any]:
        return self._http.get_json(f"/{orcid}/record")


def person_name(record: dict[str, Any]) -> str | None:
    name = (record.get("person") or {}).get("name") or {}
    given = (name.get("given-names") or {}).get("value")
    family = (name.get("family-name") or {}).get("value")
    parts = [part for part in (given, family) if part]
    return " ".join(parts) if parts else None


def employments(record: dict[str, Any]) -> list[dict[str, Any]]:
    """返回 [{"organization": str, "role": str|None, "start_year": int|None}]。"""
    groups = ((record.get("activities-summary") or {}).get("employments") or {}).get("affiliation-group") or []
    results: list[dict[str, Any]] = []
    for group in groups:
        for summary in group.get("summaries") or []:
            item = summary.get("employment-summary") or {}
            start = item.get("start-date") or {}
            year = (start.get("year") or {}).get("value")
            results.append(
                {
                    "organization": (item.get("organization") or {}).get("name"),
                    "role": item.get("role-title"),
                    "start_year": int(year) if year else None,
                }
            )
    return results
