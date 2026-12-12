"""全文抽取与引用句定位测试（不依赖真实 PDF 下载）。"""

from __future__ import annotations

from scholartrace.research.fulltext import (
    PageText,
    citation_needles,
    detect_section,
    find_mentions,
    open_access_pdf,
    split_sentences,
)


def test_split_sentences_keeps_punctuation() -> None:
    assert split_sentences("First sentence. Second question? Third!") == [
        "First sentence.",
        "Second question?",
        "Third!",
    ]


def test_citation_needles_for_rgat() -> None:
    needles = citation_needles(
        "Relational Graph Attention Network for Aspect-based Sentiment Analysis",
        first_author_surname="Wang",
        year=2020,
    )
    lower = [n.lower() for n in needles]
    assert "relational graph attention" in lower
    assert "rgat" in lower
    assert "wang et al., 2020" in lower


def test_find_mentions_returns_sentence_with_offsets() -> None:
    text = (
        "Our baselines include Wang et al., 2020, which introduced relational "
        "graph attention over dependency trees. We follow their setup."
    )
    mentions = find_mentions([PageText(1, text)], ["Wang et al., 2020"], per_needle=1)
    assert len(mentions) == 1
    mention = mentions[0]
    assert "relational graph attention" in mention.quote
    assert text[mention.start : mention.end] == mention.quote


def test_find_mentions_skips_reference_entries() -> None:
    page = PageText(
        9,
        "Kai Wang, Weizhou Shen, Yunyi Yang, Xiaojun Quan, and Rui Wang. "
        "Relational Graph Attention Network for Aspect-based Sentiment Analysis. "
        "In Proceedings of the 58th Annual Meeting of the ACL, pages 4785-4795, 2020.",
    )
    mentions = find_mentions([page], ["Relational Graph Attention Network for Aspect-based Sentiment Analysis"])
    assert mentions == []


def test_open_access_pdf_prefers_oa_url() -> None:
    work = {"open_access": {"oa_url": "https://example.org/a.pdf"}, "locations": []}
    assert open_access_pdf(work) == "https://example.org/a.pdf"
    work = {
        "open_access": {},
        "locations": [{"landing_page_url": "https://example.org/page", "pdf_url": "https://example.org/b.pdf"}],
    }
    assert open_access_pdf(work) == "https://example.org/b.pdf"
    assert open_access_pdf({"open_access": {}, "locations": [{"landing_page_url": "https://x/page"}]}) is None


def test_citation_needles_for_sgnet_include_subtitle_head() -> None:
    needles = citation_needles(
        "SG-Net: Syntax-Guided Machine Reading Comprehension",
        first_author_surname="Wang",
        year=2020,
    )
    lower = [item.lower() for item in needles]
    assert "sg-net" in lower
    assert "syntax-guided" in lower


def test_find_mentions_accepts_short_method_name() -> None:
    text = "Syntax-Guided networks such as SG-Net are strong baselines."
    mentions = find_mentions([PageText(1, text)], ["SG-Net", "Syntax-Guided"], per_needle=1)
    assert mentions
    assert "SG-Net" in mentions[0].quote


def test_detect_section_finds_related_work_heading() -> None:
    text = "1 Introduction\nWe study ABSA.\n2 Related Work\nMany methods exist.\nGraph Encoder\nThe input is a graph."
    assert detect_section(text, len(text)) == "related_work"


def test_detect_section_ignores_body_sentence_with_method_word() -> None:
    text = "3 Method\nOur method is related to the encoder-decoder architecture.\nWe use RGAT."
    assert detect_section(text, len(text)) == "method"
