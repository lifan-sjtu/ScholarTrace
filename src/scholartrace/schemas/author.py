"""Author：目标学者或被引/引用论文的作者记录。"""

import re

from pydantic import Field, field_validator

from .base import NonEmptyStr, SchemaBase
from .enums import IdentityStatus

# ORCID iD 形如 0000-0002-1825-0097，末位可为 X。
_ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")


class Author(SchemaBase):
    author_id: NonEmptyStr
    name: NonEmptyStr
    affiliations: list[str] = Field(default_factory=list)
    homepage: str | None = None
    orcid: str | None = None
    # 键为来源名（openalex / semantic_scholar / dblp / ...），值为该来源下的 ID 列表。
    external_ids: dict[str, list[str]] = Field(default_factory=dict)
    identity_status: IdentityStatus = IdentityStatus.UNKNOWN
    # 该记录的来源 URL 或接口名，便于回查。
    sources: list[str] = Field(default_factory=list)

    @field_validator("orcid")
    @classmethod
    def _validate_orcid(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _ORCID_RE.match(value):
            raise ValueError(f"非法 ORCID 格式（应为 0000-0000-0000-000X）：{value!r}")
        return value

    @field_validator("affiliations", "sources")
    @classmethod
    def _dedupe_strings(cls, values: list[str]) -> list[str]:
        seen: list[str] = []
        for item in values:
            if item and item not in seen:
                seen.append(item)
        return seen
