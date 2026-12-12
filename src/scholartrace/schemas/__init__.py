"""数据契约（Pydantic v2）。冻结口径见 TASK.md §7 与 docs/schemas/。"""

from .author import Author
from .base import NonEmptyStr, SchemaBase
from .citation import Citation
from .claim import Claim
from .decision import BudgetSnapshot, Decision
from .document import Document
from .enums import (
    ActionName,
    CitationType,
    GapStatus,
    GapType,
    IdentityStatus,
    ParseStatus,
    ReferenceStatus,
    Sentiment,
    VerificationStatus,
    WorkflowStage,
)
from .evidence import Evidence
from .gap import EvidenceGap
from .paper import AuthorRef, Paper
from .run import CoverageSummary, RunManifest
from .verification import ScholarVerification

__all__ = [
    "ActionName",
    "Author",
    "AuthorRef",
    "BudgetSnapshot",
    "Citation",
    "CitationType",
    "Claim",
    "CoverageSummary",
    "Decision",
    "Document",
    "Evidence",
    "EvidenceGap",
    "GapStatus",
    "GapType",
    "IdentityStatus",
    "NonEmptyStr",
    "Paper",
    "ParseStatus",
    "ReferenceStatus",
    "RunManifest",
    "SchemaBase",
    "ScholarVerification",
    "Sentiment",
    "VerificationStatus",
    "WorkflowStage",
]
