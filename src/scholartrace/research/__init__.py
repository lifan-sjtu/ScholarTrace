"""研究工作流：作者消歧、代表作选择（WP1）。"""

from .author_resolution import (
    AuthorResolutionError,
    Candidate,
    Resolution,
    resolve_author,
    resolve_author_by_id,
)
from .citations import CitationBatch, collect_candidate_citations, slim_citing_work
from .discovery import DiscoveryError, DiscoveryReport, discover_target
from .representatives import paper_from_openalex, select_representatives

__all__ = [
    "AuthorResolutionError",
    "Candidate",
    "CitationBatch",
    "DiscoveryError",
    "DiscoveryReport",
    "Resolution",
    "collect_candidate_citations",
    "discover_target",
    "paper_from_openalex",
    "resolve_author",
    "resolve_author_by_id",
    "select_representatives",
    "slim_citing_work",
]
