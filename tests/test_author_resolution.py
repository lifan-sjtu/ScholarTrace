"""作者消歧测试：多信号打分、ORCID 破除并列、无法区分时报歧义。"""

from __future__ import annotations

import pytest

from scholartrace.research.author_resolution import (
    AuthorResolutionError,
    name_score,
    resolve_author,
    resolve_author_by_id,
)
from scholartrace.schemas import IdentityStatus


def target():
    from scholartrace.config import TargetProfile

    return TargetProfile(
        name="王瑞",
        english_name="Rui Wang",
        affiliations=["上海交通大学"],
        orcid=None,
    )


def record(openalex_id: str, name: str, orcid: str | None, works: int, institutions: list[str]):
    return {
        "id": f"https://openalex.org/{openalex_id}",
        "display_name": name,
        "orcid": f"https://orcid.org/{orcid}" if orcid else None,
        "works_count": works,
        "last_known_institutions": [{"display_name": item} for item in institutions],
        "topics": [],
    }


RECORDS = [
    record("A5050430253", "Rui Wang", "0000-0002-5063-5691", 522, ["Shanghai Jiao Tong University"]),
    record("A5100431149", "Rui Wang", "0000-0001-8007-2503", 265, ["Shanghai Jiao Tong University"]),
]

EMPLOYMENTS = {
    "0000-0002-5063-5691": ["Chongqing University"],
    "0000-0001-8007-2503": ["Shanghai Jiao Tong University"],
}


class FakeOpenAlex:
    def __init__(self, records):
        self.records = records

    def search_authors(self, query: str, *, per_page: int = 50):
        return list(self.records)

    def find_author_by_orcid(self, orcid: str):
        return [item for item in self.records if (item.get("orcid") or "").endswith(orcid)]

    def get_author(self, author_id: str):
        short = author_id.rsplit("/", 1)[-1].replace("openalex:", "")
        for item in self.records:
            if item["id"].endswith(short):
                return item
        raise KeyError(short)


class FakeOrcid:
    def fetch_record(self, orcid: str):
        groups = [
            {
                "summaries": [
                    {
                        "employment-summary": {
                            "organization": {"name": organization},
                            "role-title": "Associate Professor",
                            "start-date": {"year": {"value": "2021"}},
                        }
                    }
                ]
            }
            for organization in EMPLOYMENTS.get(orcid, [])
        ]
        return {
            "person": {"name": {"given-names": {"value": "Rui"}, "family-name": {"value": "Wang"}}},
            "activities-summary": {"employments": {"affiliation-group": groups}},
        }


def test_name_score_handles_chinese_order() -> None:
    assert name_score("Rui Wang", target()) == 100.0
    assert name_score("Wang Rui", target()) == 70.0
    assert name_score("Zhongrui Wang", target()) == 0.0


def test_orcid_breaks_tie_between_same_name_authors() -> None:
    resolution = resolve_author(target(), openalex=FakeOpenAlex(RECORDS), orcid=FakeOrcid())
    assert resolution.author.author_id == "openalex:A5100431149"
    assert resolution.author.identity_status is IdentityStatus.VERIFIED
    assert resolution.author.orcid == "0000-0001-8007-2503"
    assert any("ORCID" in note for note in resolution.notes)


def test_ambiguity_without_orcid_client() -> None:
    with pytest.raises(AuthorResolutionError) as excinfo:
        resolve_author(target(), openalex=FakeOpenAlex(RECORDS), orcid=None)
    assert len(excinfo.value.candidates) >= 2


def test_resolve_author_by_id_verifies_with_orcid() -> None:
    resolution = resolve_author_by_id(
        "A5100431149", target(), openalex=FakeOpenAlex(RECORDS), orcid=FakeOrcid()
    )
    assert resolution.author.author_id == "openalex:A5100431149"
    assert resolution.author.identity_status is IdentityStatus.VERIFIED


def test_explicit_identity_never_falls_back_to_namesake():
    profile = target()
    profile.openalex_id = "A5100431149"
    profile.orcid = "0000-0002-5063-5691"
    with pytest.raises(AuthorResolutionError):
        resolve_author(profile, openalex=FakeOpenAlex(RECORDS), orcid=FakeOrcid())
    profile.openalex_id = None
    with pytest.raises(AuthorResolutionError):
        resolve_author(profile, openalex=FakeOpenAlex(RECORDS[1:]))
    assert name_score("Rui Ming Wang", profile) == 0


def test_configured_id_cannot_be_overridden_by_agent():
    profile = target()
    profile.openalex_id = "A5100431149"
    with pytest.raises(AuthorResolutionError):
        resolve_author_by_id("A5050430253", profile, openalex=FakeOpenAlex(RECORDS))
