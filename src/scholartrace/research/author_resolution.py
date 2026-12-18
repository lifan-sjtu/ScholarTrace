"""作者消歧（WP1）。

OpenAlex 的同名作者非常多（实测 "Rui Wang" 有 5k+ 条记录），所以消歧必须多信号叠加：
姓名精确匹配 + 机构匹配 + ORCID 交叉核验 + 研究方向（若配置）。
只有“姓名 + ORCID 任职单位”同时对上，才把身份标成 verified；否则保持 ambiguous，
交给人工或后续 verify_author 工具处理——不得凭空推断。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from ..config import TargetProfile
from ..providers import OpenAlexClient, OrcidClient, employments, person_name, short_id
from ..schemas import Author, IdentityStatus

# 常见机构的中英文/缩写别名；未登记的机构按原名做子串匹配。
KNOWN_INSTITUTIONS: dict[str, tuple[str, ...]] = {
    "上海交通大学": ("shanghai jiao tong university", "sjtu"),
    "上海交大": ("shanghai jiao tong university", "sjtu"),
    "清华大学": ("tsinghua university",),
    "北京大学": ("peking university",),
    "浙江大学": ("zhejiang university",),
    "复旦大学": ("fudan university",),
    "南京大学": ("nanjing university",),
    "中国科学技术大学": ("university of science and technology of china", "ustc"),
}

# 分数阈值：低于该分数说明姓名都对不上，直接丢弃。
MIN_NAME_SCORE = 70.0
# 与最高分差距小于该值时视为并列，进入 ORCID 交叉核验。
TIE_MARGIN = 5.0


def normalise(text: str) -> str:
    """大小写/重音/标点归一，便于姓名与机构名比较。"""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = "".join(ch if ch.isalnum() else " " for ch in stripped.casefold())
    return " ".join(cleaned.split())


def institution_aliases(affiliations: list[str]) -> set[str]:
    aliases: set[str] = set()
    for affiliation in affiliations:
        for alias in (affiliation, *KNOWN_INSTITUTIONS.get(affiliation, ())):
            normalised = normalise(alias)
            if normalised:
                aliases.add(normalised)
    return aliases


def matches_institution(names: list[str], aliases: set[str]) -> bool:
    return any(f" {alias} " in f" {normalise(name)} " for name in names if name for alias in aliases)


def record_institutions(record: dict[str, Any]) -> list[str]:
    names = [(inst or {}).get("display_name") or "" for inst in record.get("last_known_institutions") or []]
    for item in record.get("affiliations") or []:
        if isinstance(item, dict):
            names.append((item.get("institution") or {}).get("display_name") or "")
        elif isinstance(item, str):
            names.append(item)
    return [name for name in names if name]


def build_author(record: dict[str, Any]) -> Author:
    openalex_id = short_id(str(record.get("id") or ""))
    orcid = record.get("orcid")
    if orcid:
        orcid = str(orcid).replace("https://orcid.org/", "").replace("http://orcid.org/", "").strip()
    external_ids: dict[str, list[str]] = {"openalex": [openalex_id]}
    if orcid:
        external_ids["orcid"] = [orcid]
    return Author(
        author_id=f"openalex:{openalex_id}",
        name=str(record.get("display_name") or "").strip() or openalex_id,
        affiliations=record_institutions(record),
        orcid=orcid or None,
        external_ids=external_ids,
        identity_status=IdentityStatus.UNKNOWN,
        sources=[f"https://openalex.org/{openalex_id}"],
    )


def name_score(display_name: str, target: TargetProfile) -> float:
    display = normalise(display_name)
    if not display:
        return 0.0
    best = 0.0
    for candidate in (target.english_name, target.name):
        wanted = normalise(candidate) if candidate else ""
        if not wanted:
            continue
        if display == wanted:
            best = max(best, 100.0)
        elif sorted(wanted.split()) == sorted(display.split()):
            # 支持 "Wang Rui" 这类中文姓名的英文倒序写法
            best = max(best, 70.0)
    return best


@dataclass(frozen=True)
class Candidate:
    author: Author
    score: float
    reasons: tuple[str, ...]


def score_candidate(record: dict[str, Any], target: TargetProfile) -> Candidate:
    author = build_author(record)
    score = 0.0
    reasons: list[str] = []

    name = name_score(author.name, target)
    score += name
    if name >= 100:
        reasons.append("姓名精确匹配")
    elif name > 0:
        reasons.append("姓名词序不同但字面匹配")

    if target.affiliations:
        aliases = institution_aliases(target.affiliations)
        if matches_institution(author.affiliations, aliases):
            score += 60.0
            reasons.append("机构匹配：" + "；".join(author.affiliations[:2]))

    if target.orcid and author.orcid and normalise(author.orcid) == normalise(target.orcid):
        score += 80.0
        reasons.append("配置的 ORCID 命中")

    direction = normalise(target.research_direction) if target.research_direction else ""
    if direction:
        topics = " ".join(normalise((t or {}).get("display_name") or "") for t in record.get("topics") or [])
        if any(token in topics for token in direction.split() if len(token) > 2):
            score += 15.0
            reasons.append("研究方向主题命中")

    works = int(record.get("works_count") or 0)
    score += min(works / 1000.0, 1.0) * 5.0
    return Candidate(author=author, score=round(score, 2), reasons=tuple(reasons))


class AuthorResolutionError(RuntimeError):
    def __init__(self, message: str, candidates: list[Candidate] | None = None) -> None:
        super().__init__(message)
        self.candidates = candidates or []


@dataclass
class Resolution:
    author: Author
    candidates: list[Candidate]
    notes: list[str]


def _orcid_verifies(candidate: Candidate, target: TargetProfile, orcid_client: OrcidClient) -> bool:
    if not candidate.author.orcid:
        return False
    record = orcid_client.fetch_record(candidate.author.orcid)
    name = person_name(record) or ""
    if name_score(name, target) < MIN_NAME_SCORE:
        return False
    aliases = institution_aliases(target.affiliations) if target.affiliations else set()
    if not aliases:
        return False
    history = [item["organization"] for item in employments(record) if item.get("organization")]
    return matches_institution(history, aliases)


def _with_status(author: Author, status: IdentityStatus) -> Author:
    return author.model_copy(update={"identity_status": status})


def resolve_author_by_id(
    openalex_id: str,
    target: TargetProfile,
    *,
    openalex: OpenAlexClient,
    orcid: OrcidClient | None = None,
) -> Resolution:
    """按人工指定的 OpenAlex ID 解析作者；仍用 ORCID 任职单位做二次核验。"""
    openalex_id = short_id(openalex_id.removeprefix("openalex:"))
    record = openalex.get_author(openalex_id)
    author = build_author(record)
    if author.author_id != f"openalex:{openalex_id}" or (
        target.openalex_id and short_id(target.openalex_id.removeprefix("openalex:")) != openalex_id
    ):
        raise AuthorResolutionError("OpenAlex ID 与目标或返回记录不符")
    if name_score(author.name, target) < MIN_NAME_SCORE:
        raise AuthorResolutionError("作者姓名与目标不符")
    if target.orcid and author.orcid != short_id(target.orcid):
        raise AuthorResolutionError("ORCID 缺失或与指定标识冲突")
    notes = [f"按指定 OpenAlex ID 解析：{author.author_id}"]
    matches = [name for name in author.affiliations if matches_institution([name], institution_aliases(target.affiliations))]
    if matches:
        notes.append(f"OpenAlex 机构匹配 {matches[0]}")

    status = IdentityStatus.AMBIGUOUS
    if orcid is not None:
        try:
            if _orcid_verifies(Candidate(author, 100.0, ()), target, orcid):
                status = IdentityStatus.VERIFIED
                notes.append("ORCID 任职单位与目标机构一致")
        except Exception as exc:  # noqa: BLE001 - 核验失败不能中断解析
            notes.append(f"ORCID 核验失败：{type(exc).__name__}")
    if status == IdentityStatus.VERIFIED:
        author.sources.append(f"https://orcid.org/{author.orcid}")
    candidate = Candidate(author, 100.0, ("人工指定",))
    return Resolution(_with_status(author, status), [candidate], notes)


def resolve_author(
    target: TargetProfile,
    *,
    openalex: OpenAlexClient,
    orcid: OrcidClient | None = None,
) -> Resolution:
    notes: list[str] = []

    if target.openalex_id:
        return resolve_author_by_id(target.openalex_id, target, openalex=openalex, orcid=orcid)

    # 0) 配置里直接给了 ORCID：这是最强线索，先用它反查 OpenAlex 记录。
    if target.orcid:
        records = openalex.find_author_by_orcid(target.orcid)
        records = [r for r in records if build_author(r).orcid == short_id(target.orcid)]
        if len(records) == 1:
            author = build_author(records[0])
            if name_score(author.name, target) >= MIN_NAME_SCORE:
                status = IdentityStatus.AMBIGUOUS
                if orcid is not None:
                    try:
                        if _orcid_verifies(Candidate(build_author(records[0]), 100.0, ()), target, orcid):
                            status = IdentityStatus.VERIFIED
                            notes.append("ORCID 任职单位与目标机构一致")
                    except Exception as exc:  # noqa: BLE001 - 核验失败不能中断消歧
                        notes.append(f"ORCID 核验失败：{type(exc).__name__}")
                return Resolution(_with_status(author, status), [], notes)
        raise AuthorResolutionError("指定 ORCID 未唯一匹配目标姓名，需人工复核")

    query = target.english_name or target.name
    if not query:
        raise AuthorResolutionError("配置里既没有姓名也没有 ORCID，无法检索作者")

    records = openalex.search_authors(query, per_page=50)
    scored = [score_candidate(record, target) for record in records]
    scored = [candidate for candidate in scored if name_score(candidate.author.name, target) >= MIN_NAME_SCORE]
    if not scored:
        raise AuthorResolutionError(f"OpenAlex 未找到姓名匹配的作者：{query}")

    if target.affiliations:
        aliases = institution_aliases(target.affiliations)
        matched = [c for c in scored if matches_institution(c.author.affiliations, aliases)]
        if matched:
            scored = matched
        else:
            notes.append("同名作者均无机构匹配，结果可能不可靠")
    else:
        notes.append("配置未提供机构，无法用机构缩小范围")

    scored.sort(key=lambda c: (c.score, c.author.external_ids.get("openalex", [""])[0]), reverse=True)

    top = scored[0]
    tied = [c for c in scored[1:] if top.score - c.score < TIE_MARGIN]

    chosen = top
    if tied:
        notes.append(f"检测到 {len(tied) + 1} 个同分候选，尝试用 ORCID 任职单位区分")
        verified: list[Candidate] = []
        for candidate in [top, *tied]:
            if orcid is None:
                break
            try:
                if _orcid_verifies(candidate, target, orcid):
                    verified.append(candidate)
            except Exception as exc:  # noqa: BLE001
                notes.append(f"ORCID 核验失败（{candidate.author.name}）：{type(exc).__name__}")
        if len(verified) == 1:
            chosen = verified[0]
            notes.append("ORCID 任职单位唯一匹配，歧义已消除")
        else:
            raise AuthorResolutionError(
                "存在多个同分候选，且 ORCID 无法唯一区分；请人工指定作者或补充 ORCID",
                [top, *tied],
            )

    status = IdentityStatus.AMBIGUOUS
    if chosen.author.orcid and orcid is not None:
        try:
            if _orcid_verifies(chosen, target, orcid):
                status = IdentityStatus.VERIFIED
                notes.append("ORCID 任职单位与目标机构一致")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"ORCID 核验失败：{type(exc).__name__}")
    return Resolution(_with_status(chosen.author, status), [top, *tied, *scored[len(tied) + 1 :]][:10], notes)
