"""生成单文件交互式看板：筛选证据、展开原文上下文、回查结论与来源。

设计取舍：不引入前端构建链、不依赖外部 CDN，所有数据内嵌在一个 HTML 里，
双击即可离线查看；交互逻辑用原生 JS 完成，生成的页面可直接放进课程附录。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from html import escape
from typing import Any

from ..schemas import Evidence
from ..storage import RunStore

CSS = """
:root{--ink:#1b2733;--muted:#6b7a8c;--line:#e3e8ef;--blue:#245c8f;--bg:#f4f6f9}
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei","PingFang SC","Segoe UI",sans-serif;background:var(--bg);color:var(--ink)}
header{background:linear-gradient(135deg,#17324f,#245c8f);color:#fff;padding:22px 30px}
header h1{margin:0;font-size:21px;font-weight:600}
header p{margin:7px 0 0;font-size:12.5px;opacity:.86}
main{max-width:1180px;margin:18px auto 60px;padding:0 16px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin-bottom:16px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:13px 15px}
.card .num{font-size:25px;font-weight:700;color:var(--blue)}
.card .lbl{font-size:12px;color:var(--muted);margin-top:3px}
section{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:16px}
section h2{font-size:15px;margin:0 0 12px}
.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
input[type=search],select{border:1px solid var(--line);border-radius:8px;padding:7px 10px;font-size:13px;background:#fff;color:var(--ink)}
input[type=search]{min-width:240px}
.chip{border:1px solid var(--line);background:#fff;border-radius:14px;padding:3px 10px;font-size:12px;cursor:pointer;color:#3a4b5e}
.chip.on{background:var(--blue);border-color:var(--blue);color:#fff}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}
th{background:#f8fafc;color:#52627a;font-weight:600;font-size:12px}
tr.ev{cursor:pointer}
tr.ev:hover{background:#f7fafd}
.detail{display:none;background:#fbfcfe}
tr.ev.open + tr.detail{display:table-row}
.detail td{padding:12px 14px}
.quote{line-height:1.65;background:#fff;border-left:3px solid var(--blue);padding:10px 12px;border-radius:4px}
.meta{color:var(--muted);font-size:12px;margin-top:7px;word-break:break-all}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin:1px 3px 1px 0;background:#eef2f7;color:#28425f}
.pos{background:#e6f4ea;color:#1e7b34}.neu{background:#eef2f7;color:#28425f}.neg{background:#fdecea;color:#b3261e}
.bar{height:9px;background:#eaeff5;border-radius:5px;overflow:hidden;min-width:90px}
.bar span{display:block;height:100%;background:var(--blue)}
.incl{color:#1e7b34;font-weight:600}.muted{color:var(--muted);font-size:12px}
a{color:var(--blue)}
h3{font-size:13px;margin:16px 0 8px;color:#3a4b5e}
.count{color:var(--muted);font-size:12px;margin-left:6px}
details.dec summary{cursor:pointer;color:var(--blue);font-size:13px}
"""

JS = """
const DATA = JSON.parse(document.getElementById('payload').textContent);
const state = {q:'', paper:'', type:'', sentiment:'', kind:'', included:false, page:1};
const PAGE_SIZE = 50;
const $ = (s) => document.querySelector(s);
const TYPE_NAMES = {background:'背景',theory:'理论',method_adoption:'方法采用',dataset_reuse:'数据复用',
  code_reuse:'代码复用',method_extension:'方法扩展',comparison:'对比',other:'其他'};
const SENT_NAMES = {positive:'正面',negative:'负面',neutral:'中性',mixed:'混合',unknown:'未知'};
const KIND_NAMES = {citer_evaluative:'引用论文评价',comparison_positive:'比较优势',
  reported_result:'转述结果',weak_evaluative:'弱评价'};

function esc(s){return String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}

function match(e){
  if(state.paper && e.paper_id !== state.paper) return false;
  if(state.type && !e.types.includes(state.type)) return false;
  if(state.sentiment && e.sentiment !== state.sentiment) return false;
  if(state.kind && e.evaluation_kind !== state.kind) return false;
  if(state.included && !e.included) return false;
  if(state.q){
    const hay = (e.quote+' '+e.context+' '+e.citing_title+' '+e.paper_title).toLowerCase();
    if(!hay.includes(state.q.toLowerCase())) return false;
  }
  return true;
}

function render(){
  const rows = DATA.evidence.filter(match);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  if(state.page > pages) state.page = pages;
  const start = (state.page - 1) * PAGE_SIZE;
  const visible = rows.slice(start, start + PAGE_SIZE);
  $('#count').textContent = rows.length + ' / ' + DATA.evidence.length;
  $('#pageinfo').textContent = `第 ${state.page} / ${pages} 页`;
  $('#prev').disabled = state.page <= 1;
  $('#next').disabled = state.page >= pages;
  $('#rows').innerHTML = visible.map((e,i) => {
    const tags = e.types.map(t => `<span class="tag">${TYPE_NAMES[t]||t}</span>`).join('') || '<span class="tag">未分类</span>';
    const detail = `
      <tr class="detail"><td colspan="8">
        <div class="quote">${esc(e.quote)}</div>
        <div class="meta">上下文：${esc(e.context) || '（未扩展）'}</div>
        <div class="meta">位置：第 ${e.page||'?'} 页 ${e.section?'· '+esc(e.section):''} ${e.offsets?('· 字符 '+esc(e.offsets)):''}
          · 文档 ${esc(e.document_id)} · 核验 ${esc(e.verification_status)}</div>
        <div class="meta">被引代表作：${esc(e.paper_title)}；引用文献：${esc(e.citing_title)} ${e.citing_url?`· <a target="_blank" href="${esc(e.citing_url)}">来源</a>`:''}
          ${e.document_url?`· <a target="_blank" href="${esc(e.document_url)}">全文</a>`:''}</div>
        ${e.reason?`<div class="meta">判定理由：${esc(e.reason)}</div>`:''}
      </td></tr>`;
    return `<tr class="ev" data-i="${i}">
      <td>${esc(e.evidence_id)}</td>
      <td>${esc((e.citing_title||e.document_id).slice(0,60))}</td>
      <td>${esc((e.paper_title||e.paper_id).slice(0,42))}</td>
      <td>第 ${e.page||'?'} 页</td>
      <td>${tags}</td>
      <td><span class="tag ${e.sentiment==='positive'?'pos':e.sentiment==='negative'?'neg':'neu'}">${SENT_NAMES[e.sentiment]||e.sentiment}</span></td>
      <td>${e.evaluation_kind||'—'}</td>
      <td class="${e.included?'incl':''}">${e.included?'✔ 纳入':'—'}</td>
    </tr>${detail}`;
  }).join('') || '<tr><td colspan="8" class="muted">没有符合筛选条件的证据</td></tr>';
  document.querySelectorAll('tr.ev').forEach(tr => tr.addEventListener('click', () => tr.classList.toggle('open')));
}

function init(){
  const papers = DATA.papers.map(p => `<option value="${esc(p.paper_id)}">${esc(p.title.slice(0,48))}</option>`).join('');
  $('#paper').innerHTML = '<option value="">全部代表作</option>' + papers;
  $('#type').innerHTML = '<option value="">全部用途</option>' + Object.entries(TYPE_NAMES)
    .filter(([k]) => DATA.evidence.some(e => e.types.includes(k)))
    .map(([k,v]) => `<option value="${k}">${v}</option>`).join('');
  $('#sentiment').innerHTML = '<option value="">全部倾向</option>' + Object.entries(SENT_NAMES)
    .filter(([k]) => DATA.evidence.some(e => e.sentiment===k))
    .map(([k,v]) => `<option value="${k}">${v}</option>`).join('');
  $('#kind').innerHTML = '<option value="">全部评价类型</option>' + Object.entries(KIND_NAMES)
    .filter(([k]) => DATA.evidence.some(e => e.evaluation_kind===k))
    .map(([k,v]) => `<option value="${k}">${v}</option>`).join('');
  const incl = document.querySelectorAll('.chip[data-incl]');
  incl.forEach(c => c.addEventListener('click', () => {
    state.included = !state.included; c.classList.toggle('on'); render();
  }));
  $('#q').addEventListener('input', ev => { state.q = ev.target.value; render(); });
  $('#paper').addEventListener('change', ev => { state.paper = ev.target.value; render(); });
  $('#type').addEventListener('change', ev => { state.type = ev.target.value; render(); });
  $('#sentiment').addEventListener('change', ev => { state.sentiment = ev.target.value; state.page = 1; render(); });
  $('#kind').addEventListener('change', ev => { state.kind = ev.target.value; state.page = 1; render(); });
  $('#prev').addEventListener('click', () => { state.page -= 1; render(); });
  $('#next').addEventListener('click', () => { state.page += 1; render(); });
  render();
}
document.addEventListener('DOMContentLoaded', init);
"""


def _load_json(path: Any, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _documents_index(store: RunStore) -> dict[str, dict[str, Any]]:
    documents = _load_json(store.run_dir / "documents.json", []) or []
    return {item.get("document_id"): item for item in documents}


def _works_index(store: RunStore) -> dict[str, dict[str, Any]]:
    works = _load_json(store.run_dir / "citing_works.json", []) or []
    return {item.get("paper_id"): item for item in works if item.get("paper_id")}


def _decisions(store: RunStore) -> list[dict[str, Any]]:
    path = store.run_dir / "decision_log.jsonl"
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
    return items


def build_payload(store: RunStore) -> dict[str, Any]:
    """把运行产物整理成前端需要的扁平结构（隐藏实现细节，便于筛选）。"""
    evidence = list(_load_json(store.run_dir / "evidence.json", []) or [])
    citations = _load_json(store.run_dir / "candidate_citations.json", []) or []
    papers = _load_json(store.run_dir / "representative_papers.json", []) or []
    claims = _load_json(store.run_dir / "claims.json", []) or []
    gaps = _load_json(store.run_dir / "gaps.json", []) or []
    documents = _documents_index(store)
    works = _works_index(store)

    citation_index = {item.get("citation_id"): item for item in citations}
    paper_index = {item.get("paper_id"): item for item in papers}

    items = []
    for item in evidence:
        citation = citation_index.get(item.get("citation_id")) or {}
        citing_id = citation.get("citing_paper_id") or ""
        work = works.get(citing_id) or {}
        paper = paper_index.get(citation.get("cited_paper_id") or "") or {}
        document = documents.get(item.get("document_id")) or {}
        items.append(
            {
                "evidence_id": item.get("evidence_id"),
                "citation_id": item.get("citation_id"),
                "document_id": item.get("document_id"),
                "paper_id": citation.get("cited_paper_id") or "",
                "paper_title": paper.get("title") or "",
                "citing_title": work.get("title") or citation.get("citing_paper_id") or "",
                "citing_url": (work.get("doi") and f"https://doi.org/{work['doi']}")
                or (work.get("source_url") if isinstance(work, dict) else "")
                or "",
                "document_url": document.get("url") or "",
                "page": item.get("page"),
                "section": item.get("section"),
                "offsets": f"{item.get('offsets')[0]}-{item.get('offsets')[1]}" if item.get("offsets") else "",
                "quote": item.get("quote"),
                "context": item.get("context"),
                "types": list(item.get("citation_types") or []),
                "sentiment": item.get("sentiment"),
                "evaluation_kind": item.get("evaluation_kind"),
                "verification_status": item.get("verification_status"),
                "included": item.get("included"),
                "reason": item.get("reason"),
            }
        )

    return {
        "run_id": store.run_id,
        "evidence": items,
        "papers": [{"paper_id": p.get("paper_id"), "title": p.get("title") or "", "year": p.get("year")} for p in papers],
        "claims": claims,
        "gaps": [{"type": g.get("type"), "priority": g.get("priority"), "status": g.get("status")} for g in gaps],
        "decisions": [
            {"step": d.get("step"), "stage": d.get("stage"), "action": d.get("action"), "reason": d.get("reason")}
            for d in _decisions(store)
        ],
    }


def render_dashboard(store: RunStore, *, generated_at: datetime | None = None) -> str:
    """渲染单文件交互式 HTML；缺失的产物按空处理。"""
    payload = build_payload(store)
    stamp = (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    evidence = payload["evidence"]
    included = sum(1 for item in evidence if item["included"])
    sentiment: dict[str, int] = {}
    types: dict[str, int] = {}
    for item in evidence:
        sentiment[item["sentiment"]] = sentiment.get(item["sentiment"], 0) + 1
        for name in item["types"] or ["other"]:
            types[name] = types.get(name, 0) + 1
    gap_counts: dict[str, int] = {}
    for gap in payload["gaps"]:
        gap_counts[str(gap["type"])] = gap_counts.get(str(gap["type"]), 0) + 1

    def tags(counter: dict[str, int], css: dict[str, str] | None = None) -> str:
        if not counter:
            return '<span class="muted">—</span>'
        return "".join(
            f'<span class="tag {(css or {}).get(k, "")}">{escape(k)} {v}</span>'
            for k, v in sorted(counter.items(), key=lambda kv: -kv[1])
        )

    claim_rows = []
    for claim in payload["claims"]:
        claim_rows.append(
            "<tr>"
            f'<td>{escape(str(claim.get("claim_id")))}</td>'
            f'<td class="quote">{escape(str(claim.get("text") or ""))}</td>'
            f'<td class="muted">{escape(", ".join(map(str, claim.get("evidence_ids") or [])))}</td>'
            f'<td>{escape(str(claim.get("verification_status")))}</td>'
            "</tr>"
        )

    paper_rows = []
    for paper in payload["papers"]:
        count = sum(1 for item in evidence if item["paper_id"] == paper["paper_id"])
        width = min(100, count * 8)
        paper_rows.append(
            "<tr>"
            f'<td>{escape((paper["title"] or paper["paper_id"])[:80])}</td>'
            f'<td>{escape(str(paper.get("year") or "—"))}</td>'
            f'<td>{count}</td>'
            f'<td><div class="bar"><span style="width:{width}%"></span></div></td>'
            "</tr>"
        )

    decision_rows = "".join(
        "<tr>"
        f'<td>{escape(str(item.get("step")))}</td>'
        f'<td>{escape(str(item.get("stage")))}</td>'
        f'<td>{escape(str(item.get("action")))}</td>'
        f'<td class="muted">{escape(str(item.get("reason") or "")[:130])}</td>'
        "</tr>"
        for item in payload["decisions"][-60:]
    )

    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    body = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScholarTrace · {escape(store.run_id)}</title><style>{CSS}</style></head>
<body><header>
<h1>ScholarTrace 证据看板 · {escape(store.run_id)}</h1>
<p>生成时间 {stamp} · 点开任意一行查看原文上下文与来源；所有数字来自同目录 JSON/CSV 产物</p>
</header><main>
<div class="cards">
  <div class="card"><div class="num">{len(payload["papers"])}</div><div class="lbl">代表作</div></div>
  <div class="card"><div class="num">{len(evidence)}</div><div class="lbl">正文引用证据</div></div>
  <div class="card"><div class="num">{included}</div><div class="lbl">纳入正向结论</div></div>
  <div class="card"><div class="num">{len(payload["claims"])}</div><div class="lbl">结论条目</div></div>
  <div class="card"><div class="num">{len(payload["decisions"])}</div><div class="lbl">决策步数</div></div>
</div>

<section><h2>证据筛选</h2>
<div class="filters">
  <input id="q" type="search" placeholder="搜索原文、标题、上下文…">
  <select id="paper"></select>
  <select id="type"></select>
  <select id="sentiment"></select>
  <select id="kind"></select>
  <span class="chip" data-incl="1">仅看纳入结论</span>
  <span class="count" id="count"></span>
</div>
<table><thead><tr><th>证据</th><th>引用文献</th><th>被引代表作</th><th>位置</th><th>用途</th><th>倾向</th><th>评价类型</th><th>纳入</th></tr></thead>
<tbody id="rows"></tbody></table>
<div class="pager"><button id="prev">上一页</button><span id="pageinfo"></span><button id="next">下一页</button></div>
<p class="muted">点击行展开：原文短引、上下文、页码、来源链接、判定理由。</p>
</section>

<section><h2>结论与证据回查</h2>
<table><thead><tr><th>编号</th><th>结论</th><th>证据编号</th><th>状态</th></tr></thead>
<tbody>{''.join(claim_rows) or '<tr><td colspan="4" class="muted">暂无结论</td></tr>'}</tbody></table>
</section>

<section><h2>代表作覆盖</h2>
<table><thead><tr><th>代表作</th><th>年份</th><th>证据数</th><th>覆盖</th></tr></thead>
<tbody>{''.join(paper_rows) or '<tr><td colspan="4" class="muted">暂无代表作</td></tr>'}</tbody></table>
<p class="muted">用途：{tags(types)}</p>
<p class="muted">倾向：{tags(sentiment, {"positive": "pos", "negative": "neg"})}</p>
<p class="muted">缺口：{tags(gap_counts)}</p>
</section>

<section><details class="dec"><summary>过程记录：最近 60 条决策（点开）</summary>
<table><thead><tr><th>步</th><th>阶段</th><th>动作</th><th>理由</th></tr></thead>
<tbody>{decision_rows or '<tr><td colspan="4" class="muted">暂无决策</td></tr>'}</tbody></table>
</details></section>

<p class="muted">本页由 <code>python -m scholartrace.cli dashboard --run-id {escape(store.run_id)}</code> 生成，
离线可用；原始数据见 evidence.json / candidate_citations.json / decision_log.jsonl。</p>
</main>
<script id="payload" type="application/json">{payload_json}</script>
<script>{JS}</script>
</body></html>"""
    path = store.run_dir / "dashboard.html"
    path.write_text(body, encoding="utf-8")
    return str(path)
