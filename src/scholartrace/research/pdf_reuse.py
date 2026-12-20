"""Opt-in reuse of public PDF bytes only, after a fresh URL selection."""
import hashlib
import json
import os
import threading
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

_LOCK = threading.Lock()


@lru_cache(maxsize=16)
def _index(root: Path, current: Path):
    entries = {}
    for manifest in sorted(root.glob("*/documents.json"), reverse=True):
        if manifest.parent == current or manifest.is_symlink() or manifest.parent.is_symlink():
            continue
        try:
            records = json.loads(manifest.read_text(encoding="utf8"))
            if not isinstance(records, list):
                continue
            for item in records:
                if not isinstance(item, dict) or item.get("parse_status") != "parsed":
                    continue
                url = item.get("url")
                path = manifest.parent / "pdfs" / Path(item["local_path"]).name
                if (isinstance(url, str) and path.suffix.lower() == ".pdf"
                        and path.resolve().is_relative_to(manifest.parent) and path.is_file()):
                    entries.setdefault(url, []).append((path, item["sha256"]))
        except (ValueError, KeyError, OSError, TypeError):
            continue
    return entries


def reuse_pdf(url, path, max_bytes):
    if os.getenv("SCHOLARTRACE_REUSE_PDFS") != "1" or path.parent.name != "pdfs":
        return None
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.username or parts.query or parts.fragment:
        return None
    current = path.parent.parent.resolve()
    with _LOCK:
        matches = _index(current.parent, current).get(url, ())
    for source, expected in matches:
        try:
            if not 20000 <= source.stat().st_size <= max_bytes:
                continue
            body = source.read_bytes()
            if not body.startswith(b"%PDF") or hashlib.sha256(body).hexdigest() != expected:
                continue
            path.write_bytes(body)
            row = {"source_run": source.parent.parent.name, "file": path.name, "sha256": expected,
                   "url_hash": hashlib.sha256(url.encode()).hexdigest()}
            with _LOCK, (current / "pdf_reuse.jsonl").open("a", encoding="utf8") as log:
                log.write(json.dumps(row) + "\n")
            return path, expected
        except OSError:
            continue
    return None
