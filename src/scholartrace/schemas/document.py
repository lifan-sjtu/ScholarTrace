"""Document：候选论文的全文获取与解析记录。

原则（TASK.md §9）：保存来源、版本与哈希；无法取得全文时标记未知，
不得用摘要或二手描述冒充正文证据。
"""

import re

from pydantic import Field, field_validator

from .base import NonEmptyStr, SchemaBase
from .enums import ParseStatus

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class Document(SchemaBase):
    document_id: NonEmptyStr
    paper_id: NonEmptyStr
    # 版本标识：preprint / published / v2 等，来自来源而非推测。
    version: str | None = None
    url: str | None = None
    sha256: str | None = None
    local_path: str | None = None
    # grobid / pymupdf / rule_based ...
    parser: str | None = None
    parse_status: ParseStatus = ParseStatus.PENDING

    @field_validator("sha256")
    @classmethod
    def _validate_sha256(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _SHA256_RE.match(value.lower()):
            raise ValueError(f"sha256 应为 64 位十六进制：{value!r}")
        return value.lower()

    @field_validator("parse_status")
    @classmethod
    def _guard_parsed_without_file(cls, value: ParseStatus) -> ParseStatus:
        # 无法在此处访问 local_path，真正的“文件存在性”校验放在 storage/解析层。
        return value
