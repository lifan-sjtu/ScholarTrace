import hashlib
import json

from scholartrace.research.pdf_reuse import reuse_pdf


def test_reuse_requires_exact_url_digest_opt_in_and_separate_copy(tmp_path, monkeypatch):
    old = tmp_path / "old" / "pdfs"
    old.mkdir(parents=True)
    new = tmp_path / "new" / "pdfs"
    new.mkdir(parents=True)
    dest = new / "paper.pdf"
    pdf = old / "old.pdf"
    content = b"%PDF" + bytes(21000)
    url = "https://example.org/paper.pdf"
    digest = hashlib.sha256(content).hexdigest()
    row = dict(url=url, local_path=str(pdf), sha256=digest, parse_status="parsed")
    pdf.write_bytes(content)
    (old.parent / "documents.json").write_text(json.dumps([row]), encoding="utf8")
    monkeypatch.delenv("SCHOLARTRACE_REUSE_PDFS", raising=False)
    assert not reuse_pdf(url, dest, 30000)
    monkeypatch.setenv("SCHOLARTRACE_REUSE_PDFS", "1")
    assert not reuse_pdf(url + "?token=value", dest, 30000)
    assert not reuse_pdf(url + "x", dest, 30000)
    assert not reuse_pdf(url, dest, 20000)
    assert reuse_pdf(url, dest, 30000) == (dest, digest)
    pdf.write_bytes(content + b"x")
    assert dest.read_bytes() == content
    assert not reuse_pdf(url, dest, 30000)
    log = json.loads((new.parent / "pdf_reuse.jsonl").read_text(encoding="utf8"))
    assert log["source_run"] == "old" and log["sha256"] == digest
