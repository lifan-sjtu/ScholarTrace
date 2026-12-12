"""外部数据源客户端：OpenAlex / Semantic Scholar / ORCID / Unpaywall。"""

from .errors import ProviderError
from .http import HttpClient
from .openalex import OpenAlexClient, short_id
from .orcid import OrcidClient, employments, person_name
from .semantic_scholar import SemanticScholarClient
from .unpaywall import UnpaywallClient

__all__ = [
    "HttpClient",
    "OpenAlexClient",
    "OrcidClient",
    "ProviderError",
    "SemanticScholarClient",
    "UnpaywallClient",
    "employments",
    "person_name",
    "short_id",
]
