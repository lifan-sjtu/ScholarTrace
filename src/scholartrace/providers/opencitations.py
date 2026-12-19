"""Retrieve live DOI citation links, enriching a bounded subset via OpenAlex."""
import re
from concurrent.futures import ThreadPoolExecutor

from .errors import ProviderError
from .http import HttpClient
from .openalex import short_id


def citation_links(doi):
    with HttpClient(base_url="https://api.opencitations.net", max_retries=1) as client:
        rows = client.get_json(f"/index/v2/citations/doi:{doi}")
    links = {}
    for edge in rows:
        if f"doi:{doi.lower()}" not in edge["cited"].lower().split():
            continue
        match = re.search(r"\bopenalex:(W\d+)\b", edge["citing"])
        if match:
            links[match[1]] = edge["citing"]
    return len(rows), links


def enrich_links(links, client, known, limit=30):
    def fetch(wid):
        try:
            work = client.get_work(wid)
        except ProviderError:
            return None
        if short_id(work.get("id") or "") != wid or not work.get("title"):
            return None
        return {**work, "_source": "opencitations"}

    ids = sorted((k for k in links if k not in known),
                 key=lambda k: ("doi:10.18653/" not in links[k], k))[:limit]
    with ThreadPoolExecutor(max_workers=3) as pool:
        return [w for w in pool.map(fetch, ids) if w]
