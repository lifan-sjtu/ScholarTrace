"""GROBID TEI 解析与参考文献匹配测试（不依赖 Docker）。"""

from __future__ import annotations

from pathlib import Path

from scholartrace.research.grobid import extract_references, match_target, parse_pdf

TEI = """<?xml version="1.0" encoding="UTF-8"?>
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text><body>
    <p>We adopt RGAT <ref type="bibr" target="#b1" n="12">[12]</ref>.</p>
  </body></text>
  <teiHeader>
    <listBibl>
      <biblStruct xml:id="b1">
        <analytic><title level="a">Relational Graph Attention Network for Aspect-based Sentiment Analysis</title></analytic>
        <monogr><imprint><date when="2020"/></imprint></monogr>
        <idno type="DOI">10.1234/rgat</idno>
      </biblStruct>
      <biblStruct xml:id="b2">
        <analytic><title level="a">Another Paper on Syntax</title></analytic>
        <monogr><imprint><date when="2020"/></imprint></monogr>
      </biblStruct>
    </listBibl>
  </teiHeader>
</TEI>"""


def test_extract_references_and_match_by_doi() -> None:
    refs = extract_references(TEI)
    assert len(refs) == 2
    match = match_target(
        refs,
        title="Relational Graph Attention Network for Aspect-based Sentiment Analysis",
        doi="10.1234/rgat",
        year=2020,
    )
    assert match is not None
    assert match["marker"] == "12"
    assert match["doi"] == "10.1234/rgat"


def test_extract_references_match_by_title_without_doi() -> None:
    refs = extract_references(TEI)
    match = match_target(
        refs,
        title="Relational Graph Attention Network for Aspect-based Sentiment Analysis",
        year=2020,
    )
    assert match is not None
    assert match["marker"] == "12"


def test_parse_pdf_without_grobid_url_returns_none(tmp_path: Path) -> None:
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    assert parse_pdf(pdf) is None
