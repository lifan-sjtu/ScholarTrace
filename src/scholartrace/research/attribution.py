"""Document-local links between a cited method, an implementation and a result."""
import re

_GENERIC = {"NMT", "MT", "BERT", "LLM", "BLEU", "CNN", "RNN", "LSTM", "SOTA", "SMT",
            "NER", "GAT", "WMT", "F1", "NLP", "GPT", "UNMT", "MRC", "LARGE", "BASE"}
_ALIAS = r"[A-Z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*"
_ACTION = r"\bwe\s+(?:(?:also|further|directly|then)\s+)?(?:use|adopt|employ|extend|implement|incorporate|integrate|revise|build on)\s+"
_BLOCK = re.compile(r"\b(?:baseline|comparison|compare\w*|instead|unlike|not|never|without|rather|"
                    r"outperform\w*|survey|review|dataset|corpus|results? of|scores? of)\b", re.I)


def aliases(quote):
    """Only names actually printed in the anchor may be retrieved elsewhere."""
    found = re.findall(rf"(?:\((?:(?:hereafter|called|denoted as)\s+)?({_ALIAS})\)|"
                       rf"(?<![\w-])({_ALIAS})\s*(?=\[\d+\]|\([A-Z][\w-]+ et al))", quote)
    return sorted({a or b for a, b in found if 2 <= len(a or b) <= 22 and
                   (a or b).upper() not in _GENERIC and sum(x.isupper() for x in a or b) >= 2})


def mentions(text, alias):
    return re.finditer(r"(?<![\w+-])" + re.escape(alias) + r"(?![\w+-])", text)


def extra_spans(pages, evidence, names):
    """Retrieve exact, page-local uses and table rows, including non-adjacent pages."""
    hits = []
    for page in pages:
        text = page.text
        references = re.search(r"\b(?:References|Bibliography)\b", text)
        if references and page.page >= evidence.page:
            text = text[:references.start()]
        for name in names:
            for m in mentions(text, name):
                if page.page == evidence.page and evidence.offsets[0] <= m.start() < evidence.offsets[1]:
                    continue
                start, end = max(0, m.start()-300), min(len(text), m.end()+340)
                near = text[start:end]
                kind = "alias_context"
                if re.search(_ACTION, near, re.I):
                    kind = "alias_action"
                elif len(re.findall(r"\d+\.\d+", near)) >= 3:
                    kind = "alias_table"
                hits.append(dict(page=page.page, start=start, end=end, kind=kind, text=near))
        if references and page.page >= evidence.page:
            break
    hits.sort(key=lambda h: (h["kind"] == "alias_context", h["kind"] == "alias_table",
                             abs(h["page"] - evidence.page)))
    return hits[:4]


def binding(pages, quote, marker, support, page_number):
    """Require a unique citation anchor and an independently attested first-person use."""
    if not marker or marker.startswith("extension:") or marker not in quote or not support:
        return None
    if quote not in " ".join(p.text for p in pages):
        return None
    if _BLOCK.search(quote) or _BLOCK.search(support) or not any(
            p.page == page_number and support in p.text for p in pages):
        return None
    if len(re.findall(r"\[[\d,; –-]+\]|\b(?:19|20)\d\d[a-z]?\b", quote)) != 1:
        return None
    for alias in aliases(quote):
        # A nearby acronym alone cannot bind two different cited methods.
        anchor = re.escape(alias) + r"\)?\s*[\[(]?" + re.escape(marker)
        if not re.search(r"(?<![\w+-])" + anchor, quote):
            continue
        for m in mentions(support, alias):
            if not re.search(_ACTION + r"(?:the |an? )?(?:original )?$", support[:m.start()], re.I):
                continue
            if re.search(r"\[[\d,; –-]+\]|\b(?:19|20)\d\d[a-z]?\b", support) and support not in quote:
                continue
            other = re.compile(r"(?<![\w+-])" + re.escape(alias) +
                               r"\)?\s*(\[\d+\]|\([A-Z][\w-]+ et al[^)]*\))")
            if any(marker not in x[1] for p in pages for x in other.finditer(p.text)):
                continue
            return alias
    return None


def table_rows(path, page_numbers):
    """Read PDF word coordinates; preserve cells in visual row order for review only."""
    if not path or not page_numbers:
        return []
    import pymupdf

    rows = []
    try:
        with pymupdf.open(path) as doc:
            for number in sorted(page_numbers)[:3]:
                lines = []
                for word in sorted(doc[number-1].get_text("words"), key=lambda w: w[1]):
                    if not lines or word[1] - lines[-1][0][1] > 2.5:
                        lines.append([])
                    lines[-1].append(word)
                numeric = [i for i, line in enumerate(lines)
                           if sum(bool(re.fullmatch(r"[-+]?\d+(?:\.\d+)?%?", w[4])) for w in line) >= 2]
                wanted = {j for i in numeric for j in range(max(0, i-2), min(len(lines), i+2))}
                for i in sorted(wanted)[:24]:
                    line = sorted(lines[i], key=lambda w: w[0])
                    rows.append(dict(page=number, y=round(line[0][1], 1),
                                     cells=[[round(w[0]), w[4]] for w in line[:16]]))
    except (ValueError, OSError, IndexError, RuntimeError):
        return []
    return rows


def following_action(pages, quote, surname, marker):
    """Resolve a leading author citation even when an old extractor split at 'et al.'."""
    if not quote or not surname or not marker:
        return False
    matches = [(p, m.start()) for p in pages for m in re.finditer(re.escape(quote), p.text)]
    if len(matches) != 1:
        return False
    page, start = matches[0]
    text = page.text[max(0, start-100):start+len(quote)]
    prefix = rf"\bFollowing\s+{re.escape(surname)}\s+et\s+al\.\s*{re.escape(marker)},\s+"
    hit = re.search(prefix + _ACTION + r"([\w -]{4,120})", text, re.I)
    if not hit or hit.end() <= len(text) - len(quote) or _BLOCK.search(quote):
        return False
    return bool(re.search(r"\b(?:encoder|decoder|architecture|network|algorithm|module|layer|"
                          r"mechanism|attention|embedding|representation|loss|objective|framework)\b",
                          hit[1], re.I))


def metric_chain(pages, quote, marker):
    """Resolve a cited measurement procedure against a defined experimental abbreviation."""
    if not marker or marker not in quote or _BLOCK.search(quote) or not any(quote in p.text for p in pages):
        return None
    citations = re.findall(r"\[[\d,; –-]+\]|\b(?:19|20)\d\d[a-z]?\b", quote)
    if len(citations) != 1:
        return None
    m = re.search(r"\bwe (?:can )?(?:measure|compute|calculate|estimate) (?:the )?"
                  r"([a-z][a-z-]+ (?:distance|divergence|similarity|coefficient))\b"
                  r"[^.;]{0,115}\b(?:with|using) (?:a |the )?(?:method|procedure|approach) "
                  r"(?:used|proposed|introduced) by " + re.escape(marker) + r"\)?[.,]?$", quote, re.I)
    if not m:
        return None
    term = m[1]
    code = "".join(t[0].upper() for t in term.split())
    if code in _GENERIC:
        return None
    for p in pages:
        text = re.split(r"\b(?:References|Bibliography)\b", p.text, maxsplit=1)[0]
        for name in mentions(text, code):
            prefix = text[max(0, name.start()-45):name.start()]
            rest = text[name.end():name.end()+220].split(". ")[0]
            if not re.search(r"\b(?:indicate|denote|stand for|refer to)s?\b", rest, re.I):
                continue
            if not re.search(r"\b(?:we|our)\b", rest, re.I) or not re.search(re.escape(term), rest, re.I):
                continue
            if _BLOCK.search(prefix + rest) or re.search(r"\b(?:could|might|would|hypothetical)\b", rest, re.I):
                continue
            for hit in re.finditer(r"\b" + code + r"\s+(?:\d+\.\d+\s+){2,}\d+\.\d+", text):
                start, end = max(0, name.start()-10), min(len(text), name.end()+220)
                if abs(hit.start()-name.start()) > 1500 or not re.search(
                        r"(?i)\btable\s*\d+", text[max(0, hit.start()-750):hit.end()+750]):
                    continue
                return dict(page=p.page, code=code, term=term, definition=text[start:end],
                            row=hit[0], row_start=hit.start(), definition_start=start)
        if len(text) != len(p.text):
            break
    return None
