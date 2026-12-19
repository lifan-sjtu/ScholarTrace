"""Paper：目标学者的代表作，以及作为后续引用主体的论文元数据。"""

from pydantic import Field, field_validator

from .base import NonEmptyStr, SchemaBase

_DOI_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi:",
)


class AuthorRef(SchemaBase):
    """论文作者的最小引用；author_id 为空表示尚未消歧。"""

    author_id: str | None = None
    s2_id: str | None = None
    name: NonEmptyStr


class Paper(SchemaBase):
    paper_id: NonEmptyStr
    title: NonEmptyStr
    authors: list[AuthorRef] = Field(default_factory=list)
    incomplete_byline: bool = False
    year: int | None = None
    doi: str | None = None
    external_ids: dict[str, list[str]] = Field(default_factory=dict)
    source_urls: list[str] = Field(default_factory=list)
    citation_count: int | None = Field(default=None, ge=0)
    metadata_source: str | None = None

    @field_validator("year")
    @classmethod
    def _validate_year(cls, value: int | None) -> int | None:
        if value is not None and not 1800 <= value <= 2100:
            raise ValueError(f"年份超出合理范围：{value}")
        return value

    @field_validator("doi")
    @classmethod
    def _normalize_doi(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        lowered = text.lower()
        for prefix in _DOI_PREFIXES:
            if lowered.startswith(prefix):
                text = text[len(prefix) :]
                break
        return text or None
