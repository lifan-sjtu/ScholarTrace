"""单文件交互式看板：按“方面”切换查看运行产物，每个方面有自己的筛选项。

使用方式：
- 本地服务 `scholartrace serve` 或桌面窗口 `scripts/desktop_ui.bat`；
- `scholartrace dashboard --run-id X` 生成 `dashboard.html`，双击离线查看。

设计取舍：不引入前端构建链、不依赖外部 CDN，所有数据内嵌在一个 HTML 里；
交互逻辑用原生 JS 完成。页面顶部先选“运行”和“方面”，方面内再用下拉框筛选。
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from html import escape
from typing import Any

from ..storage import RunStore

CSS = """
:root{--ink:#1b2733;--muted:#6b7a8c;--line:#e3e8ef;--blue:#245c8f;--bg:#f4f6f9}
*{box-sizing:border-box}
body{margin:0;font-family:"Microsoft YaHei","PingFang SC","Segoe UI",sans-serif;background:var(--bg);color:var(--ink)}
header{background:linear-gradient(135deg,#17324f,#245c8f);color:#fff;padding:16px 30px}
header h1{margin:0;font-size:20px;font-weight:600}
header p{margin:6px 0 0;font-size:12.5px;opacity:.86}
.topbar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-top:12px}
.topbar label{font-size:12px;opacity:.85}
.topbar select{border:0;border-radius:7px;padding:7px 10px;font-size:13px;background:#fff;color:var(--ink);max-width:340px}
main{max-width:1200px;margin:16px auto 60px;padding:0 16px}
.tabs{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px}
.tab{border:1px solid var(--line);background:#fff;border-radius:16px;padding:6px 13px;font-size:13px;cursor:pointer;color:#3a4b5e}
.tab.on{background:var(--blue);border-color:var(--blue);color:#fff}
.pane{display:none}.pane.on{display:block}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:14px}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .num{font-size:23px;font-weight:700;color:var(--blue)}
.card .lbl{font-size:12px;color:var(--muted);margin-top:3px}
section{background:#fff;border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:14px}
section h2{font-size:14px;margin:0 0 10px}
.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:10px}
input[type=search],select{border:1px solid var(--line);border-radius:8px;padding:6px 9px;font-size:13px;background:#fff;color:var(--ink)}
input[type=search]{min-width:220px}
.filters .lbl{font-size:12px;color:var(--muted)}
.chip{border:1px solid var(--line);background:#fff;border-radius:14px;padding:3px 10px;font-size:12px;cursor:pointer;color:#3a4b5e}
.chip.on{background:var(--blue);border-color:var(--blue);color:#fff}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{background:#f8fafc;color:#52627a;font-weight:600;font-size:12px}
th.nosort{cursor:default}
tr.ev,tr.dec{cursor:pointer}
tr.ev:hover,tr.dec:hover{background:#f7fafd}
tr.open>td{background:#fbfcfe}
.detail{display:none;background:#fbfcfe}
tr.open + tr.detail{display:table-row}
.detail td{padding:11px 13px}
.quote{line-height:1.65;background:#fff;border-left:3px solid var(--blue);padding:9px 11px;border-radius:4px;white-space:pre-wrap}
.meta{color:var(--muted);font-size:12px;margin-top:6px;word-break:break-all}
.tag{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;margin:1px 3px 1px 0;background:#eef2f7;color:#28425f}
.pos{background:#e6f4ea;color:#1e7b34}.neu{background:#eef2f7;color:#28425f}.neg{background:#fdecea;color:#b3261e}
.ok{background:#e6f4ea;color:#1e7b34}.bad{background:#fdecea;color:#b3261e}.warn{background:#fff4e0;color:#8a5a00}
.bar{display:inline-block;height:9px;background:#eaeff5;border-radius:5px;overflow:hidden;min-width:80px;vertical-align:middle}
.bar span{display:block;height:100%;background:var(--blue)}
.incl{color:#1e7b34;font-weight:600}.muted{color:var(--muted);font-size:12px}
a{color:var(--blue)}
.pager{display:flex;gap:10px;align-items:center;margin-top:10px;font-size:12px;color:var(--muted)}
.pager button{border:1px solid var(--line);background:#fff;border-radius:7px;padding:4px 10px;cursor:pointer}
.pager button:disabled{opacity:.4;cursor:default}
.count{color:var(--muted);font-size:12px;margin-left:4px}
.kv{display:grid;grid-template-columns:170px 1fr;gap:5px 12px;font-size:12.5px}
.kv .k{color:var(--muted)}
.two{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media (max-width:800px){.two{grid-template-columns:1fr}}
code{background:#f1f4f8;padding:1px 5px;border-radius:4px;font-size:12px}
"""

JS = r"""
const DATA = JSON.parse(document.getElementById('payload').textContent);
const TYPE_NAMES = {background:'背景',theory:'理论',method_adoption:'方法采用',dataset_reuse:'数据复用',
  code_reuse:'代码复用',method_extension:'方法扩展',comparison:'对比',other:'其他'};
const SENT_NAMES = {positive:'正面',negative:'负面',neutral:'中性',mixed:'混合',unknown:'未知'};
const KIND_NAMES = {citer_evaluative:'引用论文评价',comparison_positive:'比较优势',
  reported_result:'转述结果',weak_evaluative:'弱评价'};
const STAGE_NAMES = {author_disambiguation:'作者消歧',representative_selection:'代表作选择',citation_collection:'候选引用',
  fulltext_acquisition:'全文获取',citation_discovery:'引用发现',citation_analysis:'引用分析',scholar_verification:'学者核验',synthesis:'结论'};
const GAP_NAMES = {fulltext_unavailable:'全文不可得',citation_not_located:'引用未定位',context_insufficient:'上下文不足',
  author_unverified:'作者未核验',unknown:'未知'};
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const sentTag = (s) => `<span class="tag ${s==='positive'?'pos':s==='negative'?'neg':'neu'}">${SENT_NAMES[s]||esc(s)}</span>`;
const typeTags = (types) => (types||[]).map(t => `<span class="tag">${TYPE_NAMES[t]||esc(t)}</span>`).join('') || '<span class="tag">未分类</span>';
const pct = (a, b) => b ? `<span class="bar"><span style="width:${Math.round(100*a/b)}%"></span></span> ${a}/${b}` : `0/0`;
const emptyRow = (n, msg) => `<tr><td colspan="${n}" class="muted">${msg||'没有符合条件的数据'}</td></tr>`;

// ---------- 方面切换 ----------
const ASPECTS = [['overview','概览'],['papers','代表作'],['citations','候选引用'],['documents','全文'],['evidence','正文证据'],
  ['stats','分类统计'],['scholars','身份核验'],['gaps','缺口与失败'],['decisions','决策过程'],['llm','模型调用'],['claims','结论']];
function showAspect(key){
  ASPECTS.forEach(([k]) => { const p = document.getElementById('pane-'+k); if(p) p.classList.toggle('on', k===key); });
  $$('.tab').forEach(t => t.classList.toggle('on', t.dataset.k===key));
  const sel = $('#aspect'); if(sel) sel.value = key;
  if(key==='evidence') renderEvidence();
  if(key==='citations') renderCitations();
  if(key==='documents') renderDocuments();
  if(key==='decisions') renderDecisions();
  if(key==='llm') renderLlm();
  if(key==='stats') renderStats();
  if(key==='gaps') renderGaps();
  history.replaceState(null, '', '#'+key);
}
function initTabs(){
  $('#tabs').innerHTML = ASPECTS.map(([k,n]) => `<span class="tab" data-k="${k}">${n}</span>`).join('');
  $$('.tab').forEach(t => t.addEventListener('click', () => showAspect(t.dataset.k)));
  $('#aspect').innerHTML = ASPECTS.map(([k,n]) => `<option value="${k}">${n}</option>`).join('');
  $('#aspect').addEventListener('change', e => showAspect(e.target.value));
  // 运行切换：服务模式下由 /api/runs 填充；静态文件下只有当前运行。
  fetch('/api/runs').then(r => r.ok ? r.json() : []).then(runs => {
    if(!Array.isArray(runs) || !runs.length) return;
    const cur = DATA.run_id;
    $('#run-select').innerHTML = runs.map(r => `<option value="${esc(r.run_id)}" ${r.run_id===cur?'selected':''}>${esc(r.run_id)}</option>`).join('');
    $('#run-select').addEventListener('change', e => { location.href = '/run/' + encodeURIComponent(e.target.value) + location.hash; });
  }).catch(() => {});
}

// ---------- 通用 ----------
function fillSelect(id, items, allLabel){
  const sel = document.getElementById(id); if(!sel) return;
  const uniq = items.filter(([v], i, arr) => arr.findIndex(x => x[0]===v) === i);
  sel.innerHTML = `<option value="">${allLabel}</option>` + uniq.map(([v,n]) => `<option value="${esc(v)}">${esc(n)}</option>`).join('');
}
function paperOptions(){ return DATA.papers.map(p => [p.paper_id, p.title.slice(0,50) + (p.year?' ('+p.year+')':'')]); }
function bindSelect(id, fn){ const el = document.getElementById(id); if(el) el.addEventListener('change', e => { fn(e.target.value); }); }

// ---------- 概览 ----------
function renderOverview(){
  const m = DATA.manifest || {};
  const c = DATA.counts;
  $('#cards').innerHTML = [
    ['代表作', c.papers], ['候选引用', c.citations], ['全文', c.documents], ['证据记录', c.evidence],
    ['已核验正文', c.verified], ['纳入正向', c.included], ['身份核验', c.scholars], ['决策', c.decisions], ['模型调用', c.model_calls]
  ].map(([l,n]) => `<div class="card"><div class="num">${n}</div><div class="lbl">${l}</div></div>`).join('');
  const cov = DATA.coverage || {};
  const metricRows = Object.entries(cov.metrics || {}).map(([k,v]) => {
    const isRatio = /coverage|ratio|share|rate|precision|recall/.test(k);
    const val = (typeof v === 'number') ? (isRatio ? (v*100).toFixed(1)+'%' : v) : '—';
    return `<div class="k">${esc(k)}</div><div>${val}</div>`;
  }).join('');
  const cls = m.classification || {};
  $('#meta').innerHTML = `<div class="kv">
    <div class="k">run_id</div><div>${esc(DATA.run_id)}</div>
    <div class="k">状态 / 停止原因</div><div>${esc(m.status||'')}${m.stop_reason?' · '+esc(m.stop_reason):''}</div>
    <div class="k">模式 / 规划</div><div>${esc(m.mode||'')} / ${esc(m.planning_mode||'(未记录)')}</div>
    <div class="k">分类器</div><div>${esc(cls.mode||'(未记录)')} · 守卫 ${cls.use_guards===false?'关':'开'} · 上下文 ${cls.use_context===false?'关':'开'} · 补查 ${cls.expand_context?'开':'关'}</div>
    <div class="k">模型</div><div>${esc(m.model||'(环境变量)')}</div>
    <div class="k">代码版本</div><div>${esc((m.git_commit||'').slice(0,7)||'(未记录)')}</div>
    <div class="k">创建时间</div><div>${esc((m.created_at||'').slice(0,19))}</div>
    <div class="k">页面生成</div><div>${esc(DATA.generated_at)}</div>
  </div>`;
  $('#coverage').innerHTML = `<div class="kv">${metricRows || '<div class="k">无</div><div>没有 coverage.json</div>'}</div>`;
}

// ---------- 代表作 ----------
function renderPapers(){
  const only = $('#papers-only').value;
  const rows = DATA.papers.filter(p => !only || (only==='has' ? p.evidence_count>0 : p.evidence_count===0));
  $('#papers-body').innerHTML = rows.map(p => `<tr>
    <td>${esc(p.title)}<div class="meta">${esc(p.paper_id)} · ${esc(p.year||'')}</div></td>
    <td>${p.candidate_count}</td><td>${p.document_count}</td><td>${p.evidence_count}</td>
    <td>${p.verified_count}</td><td>${p.included_count}</td>
    <td>${pct(p.evidence_count, Math.max(p.document_count,1))}</td>
    <td><a href="#" data-paper="${esc(p.paper_id)}" class="jump">查看证据</a></td></tr>`).join('')
    || emptyRow(7, '没有代表作');
  $$('#papers-body .jump').forEach(a => a.addEventListener('click', ev => { ev.preventDefault();
    $('#paper').value = a.dataset.paper; evState.paper = a.dataset.paper; showAspect('evidence'); }));
}

// ---------- 候选引用 ----------
function renderCitations(){
  const paper = $('#cit-paper').value, src = $('#cit-source').value, doc = $('#cit-doc').value, ev = $('#cit-ev').value;
  const rows = DATA.citations.filter(c => (!paper || c.paper_id===paper) && (!src || c.source===src)
    && (!doc || (doc==='yes') === c.has_document) && (!ev || (ev==='yes') === (c.evidence_count>0)));
  $('#cit-count').textContent = `${rows.length} / ${DATA.citations.length}`;
  $('#citations-body').innerHTML = rows.slice(0, 300).map(c => `<tr>
    <td>${esc(c.citation_id)}</td><td>${esc(c.citing_title||c.citing_paper_id)}<div class="meta">${esc(c.citing_paper_id)}</div></td>
    <td>${esc(c.paper_title||c.paper_id)}</td><td><span class="tag">${esc(c.source||'')}</span></td>
    <td>${c.has_document?'<span class="tag ok">有</span>':'<span class="tag">无</span>'}</td>
    <td>${c.evidence_count||'—'}</td></tr>`).join('') || emptyRow(6);
}

// ---------- 全文 ----------
function renderDocuments(){
  const st = $('#doc-status').value, only = $('#doc-ev').value;
  const rows = DATA.documents.filter(d => (!st || d.parse_status===st) && (!only || (only==='yes')===(d.evidence_count>0)));
  $('#doc-count').textContent = `${rows.length} / ${DATA.documents.length}`;
  $('#documents-body').innerHTML = rows.map(d => `<tr>
    <td>${esc(d.document_id)}</td><td>${esc(d.paper_title||d.paper_id)}</td>
    <td><span class="tag ${d.parse_status==='parsed'?'ok':'warn'}">${esc(d.parse_status)}</span></td>
    <td>${esc(d.parser||'—')}</td><td>${d.evidence_count||'—'}</td>
    <td>${d.url?`<a target="_blank" href="${esc(d.url)}">来源</a>`:'—'}</td>
    <td class="muted">${esc(d.local_path||'')}</td></tr>`).join('') || emptyRow(7);
}

// ---------- 正文证据 ----------
const evState = {q:'', paper:'', type:'', sentiment:'', kind:'', verified:'', included:false, page:1};
const PAGE_SIZE = 40;
function evMatch(e){
  if(evState.paper && e.paper_id !== evState.paper) return false;
  if(evState.type && !e.types.includes(evState.type)) return false;
  if(evState.sentiment && e.sentiment !== evState.sentiment) return false;
  if(evState.kind && e.evaluation_kind !== evState.kind) return false;
  if(evState.verified && e.verification_status !== evState.verified) return false;
  if(evState.included && !e.included) return false;
  if(evState.q){ const hay = (e.quote+' '+e.context+' '+e.citing_title+' '+e.paper_title).toLowerCase();
    if(!hay.includes(evState.q.toLowerCase())) return false; }
  return true;
}
function renderEvidence(){
  const rows = DATA.evidence.filter(evMatch);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  if(evState.page > pages) evState.page = pages;
  const start = (evState.page-1)*PAGE_SIZE;
  const visible = rows.slice(start, start+PAGE_SIZE);
  $('#count').textContent = `${rows.length} / ${DATA.evidence.length}`;
  $('#pageinfo').textContent = `第 ${evState.page} / ${pages} 页`;
  $('#prev').disabled = evState.page <= 1; $('#next').disabled = evState.page >= pages;
  $('#rows').innerHTML = visible.map(e => {
    const detail = `<tr class="detail"><td colspan="9">
      <div class="quote">${esc(e.quote)}</div>
      <div class="meta">上下文：${esc(e.context) || '（未扩展）'}</div>
      <div class="meta">位置：第 ${e.page||'?'} 页 ${e.section?'· '+esc(e.section):''} ${e.offsets?'· 字符 '+esc(e.offsets):''}
        · 文档 ${esc(e.document_id||'—')} · 核验 ${esc(e.verification_status)}</div>
      <div class="meta">被引代表作：${esc(e.paper_title)}；引用文献：${esc(e.citing_title)} ${e.citing_url?`· <a target="_blank" href="${esc(e.citing_url)}">来源</a>`:''}
        ${e.document_url?`· <a target="_blank" href="${esc(e.document_url)}">全文</a>`:''}</div>
      ${e.reason?`<div class="meta">判定理由：${esc(e.reason)}</div>`:''}
    </td></tr>`;
    return `<tr class="ev"><td>${esc(e.evidence_id)}</td>
      <td>${esc((e.citing_title||e.document_id||'').slice(0,60))}</td>
      <td>${esc((e.paper_title||e.paper_id).slice(0,40))}</td>
      <td>第 ${e.page||'?'} 页</td><td>${typeTags(e.types)}</td><td>${sentTag(e.sentiment)}</td>
      <td>${esc(KIND_NAMES[e.evaluation_kind]||e.evaluation_kind||'—')}</td>
      <td>${e.verification_status==='verified'?'<span class="tag ok">verified</span>':`<span class="tag warn">${esc(e.verification_status)}</span>`}</td>
      <td class="${e.included?'incl':''}">${e.included?'✔ 纳入':'—'}</td></tr>${detail}`;
  }).join('') || emptyRow(9);
  $$('#rows tr.ev').forEach(tr => tr.addEventListener('click', () => tr.classList.toggle('open')));
}

// ---------- 分类统计 ----------
function renderStats(){
  const paper = $('#stats-paper').value;
  const rows = DATA.evidence.filter(e => !paper || e.paper_id===paper);
  const types = Object.keys(TYPE_NAMES).filter(t => rows.some(e => e.types.includes(t)));
  const sents = ['positive','neutral','negative','mixed','unknown'].filter(s => rows.some(e => e.sentiment===s));
  const cross = types.map(t => `<tr><td>${TYPE_NAMES[t]}</td>${sents.map(s => `<td>${rows.filter(e => e.types.includes(t) && e.sentiment===s).length}</td>`).join('')}<td>${rows.filter(e => e.types.includes(t)).length}</td></tr>`).join('');
  $('#stats-cross').innerHTML = `<table><thead><tr><th class="nosort">用途 \\ 倾向</th>${sents.map(s => `<th class="nosort">${SENT_NAMES[s]}</th>`).join('')}<th class="nosort">合计</th></tr></thead>
    <tbody>${cross || emptyRow(sents.length+2)}</tbody></table>`;
  const byPaper = DATA.papers.map(p => { const r = DATA.evidence.filter(e => e.paper_id===p.paper_id);
    return `<tr><td>${esc(p.title.slice(0,50))}</td><td>${r.length}</td><td>${r.filter(e=>e.included).length}</td><td>${r.filter(e=>e.sentiment==='positive').length}</td><td>${r.filter(e=>e.sentiment==='negative').length}</td></tr>`; }).join('');
  $('#stats-by-paper').innerHTML = `<table><thead><tr><th class="nosort">代表作</th><th class="nosort">证据</th><th class="nosort">纳入</th><th class="nosort">正面</th><th class="nosort">负面</th></tr></thead><tbody>${byPaper || emptyRow(5)}</tbody></table>`;
  const kinds = ['citer_evaluative','comparison_positive','reported_result','weak_evaluative'];
  $('#stats-kinds').innerHTML = `<table><thead><tr><th class="nosort">正面评价类型</th><th class="nosort">条数</th></tr></thead><tbody>${
    kinds.map(k => `<tr><td>${KIND_NAMES[k]}</td><td>${rows.filter(e => e.evaluation_kind===k).length}</td></tr>`).join('')}</tbody></table>`;
}

// ---------- 缺口与失败 ----------
function renderGaps(){
  const kind = $('#gap-kind').value;
  const gapRows = DATA.gaps.map(g => `<tr><td>${esc(GAP_NAMES[g.type]||g.type)}</td><td>${esc(g.target_id||'—')}</td>
    <td>${g.priority}</td><td><span class="tag ${g.status==='resolved'?'ok':g.status==='exhausted'?'bad':'warn'}">${esc(g.status)}</span></td><td>${g.attempts}</td></tr>`).join('');
  const fails = DATA.tool_calls.filter(t => !t.ok);
  const failRows = fails.map(t => `<tr><td>${t.step}</td><td>${esc(t.tool)}</td><td>${esc(JSON.stringify(t.arguments||{}))}</td><td class="muted">${esc((t.error||'').slice(0,160))}</td></tr>`).join('');
  const llmFails = DATA.llm.filter(l => l.error).map(l => `<tr><td>${esc(l.kind)}</td><td class="muted">${esc((l.error||'').slice(0,160))}</td></tr>`).join('');
  let html = '';
  if(!kind || kind==='gaps') html += `<h3>证据缺口（${DATA.gaps.length}）</h3><table><thead><tr><th class="nosort">类型</th><th class="nosort">对象</th><th class="nosort">优先级</th><th class="nosort">状态</th><th class="nosort">尝试</th></tr></thead><tbody>${gapRows || emptyRow(5, '没有缺口')}</tbody></table>`;
  if(!kind || kind==='tools') html += `<h3>工具失败（${fails.length} / ${DATA.tool_calls.length}）</h3><table><thead><tr><th class="nosort">步</th><th class="nosort">工具</th><th class="nosort">参数</th><th class="nosort">错误</th></tr></thead><tbody>${failRows || emptyRow(4, '没有工具失败')}</tbody></table>`;
  if(!kind || kind==='llm') html += `<h3>模型调用失败（${DATA.llm.filter(l=>l.error).length}）</h3><table><thead><tr><th class="nosort">类型</th><th class="nosort">错误</th></tr></thead><tbody>${llmFails || emptyRow(2, '没有模型错误')}</tbody></table>`;
  $('#gaps-body').innerHTML = html;
}

// ---------- 决策过程 ----------
const decState = {stage:'', action:'', source:'', page:1};
function renderDecisions(){
  const rows = DATA.decisions.filter(d => (!decState.stage || d.stage===decState.stage)
    && (!decState.action || d.action===decState.action) && (!decState.source || d.decision_source===decState.source));
  const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  if(decState.page > pages) decState.page = pages;
  const start = (decState.page-1)*PAGE_SIZE;
  $('#dec-count').textContent = `${rows.length} / ${DATA.decisions.length}`;
  $('#dec-pageinfo').textContent = `第 ${decState.page} / ${pages} 页`;
  $('#dec-prev').disabled = decState.page<=1; $('#dec-next').disabled = decState.page>=pages;
  $('#decisions-body').innerHTML = rows.slice(start, start+PAGE_SIZE).map(d => {
    const call = DATA.tool_calls.find(t => t.step===d.step) || {};
    const detail = `<tr class="detail"><td colspan="7">
      <div class="meta">参数：<code>${esc(JSON.stringify(d.arguments||{}))}</code></div>
      <div class="meta">理由：${esc(d.reason||'—')}</div>
      <div class="meta">预期：${esc(d.expected_result||'—')}</div>
      <div class="meta">看到观察：${esc((d.observation_ids||[]).join(', ')||'—')} · 产生观察：${esc(d.result_id||'—')}</div>
      <div class="meta">当时可选：${(d.alternatives||[]).map(a=>`<span class="tag">${esc(a)}</span>`).join('') || '（未记录）'}</div>
      <div class="meta">预算：步 ${d.budget_before?.steps ?? '—'} → ${d.budget_after?.steps ?? '—'} · 模型调用 ${d.budget_before?.llm_calls ?? '—'} → ${d.budget_after?.llm_calls ?? '—'}</div>
      <div class="meta">工具结果：${call.ok ? '成功' : '失败 ' + esc(call.error||'')} ${call.ok ? '· <code>'+esc(JSON.stringify(call.data||{}).slice(0,300))+'</code>' : ''}</div>
    </td></tr>`;
    return `<tr class="dec"><td>${d.step}</td><td>${esc(STAGE_NAMES[d.stage]||d.stage)}</td><td>${esc(d.action)}</td>
      <td><span class="tag ${d.decision_source==='llm'?'ok':d.decision_source==='rule'?'warn':''}">${esc(d.decision_source||'—')}</span></td>
      <td>${esc((d.reason||'').slice(0,80))}</td><td>${esc((d.observation_ids||[]).join(', '))}</td><td>${esc(d.result_id||'')}</td></tr>${detail}`;
  }).join('') || emptyRow(7);
  $$('#decisions-body tr.dec').forEach(tr => tr.addEventListener('click', () => tr.classList.toggle('open')));
}

// ---------- 模型调用 ----------
function renderLlm(){
  const kind = $('#llm-kind').value, hit = $('#llm-hit').value;
  const rows = DATA.llm.filter(l => (!kind || l.kind===kind) && (!hit || String(!!l.cache_hit)===hit));
  const model = rows.filter(l => !l.local_policy);
  const durations = model.map(l => l.duration_ms||0);
  $('#llm-cards').innerHTML = [
    ['逻辑调用', rows.length], ['缓存命中', rows.filter(l=>l.cache_hit).length], ['实际模型请求', model.length],
    ['失败', rows.filter(l=>l.error).length], ['模型耗时(s)', (durations.reduce((a,b)=>a+b,0)/1000).toFixed(1)]
  ].map(([l,n]) => `<div class="card"><div class="num">${n}</div><div class="lbl">${l}</div></div>`).join('');
  $('#llm-count').textContent = `${rows.length} / ${DATA.llm.length}`;
  $('#llm-body').innerHTML = rows.slice(0, 200).map((l,i) => `<tr><td>${i+1}</td><td>${esc(l.kind)}</td>
    <td>${l.local_policy?'<span class="tag">本地规则</span>':l.cache_hit?'<span class="tag ok">缓存</span>':'<span class="tag neu">请求</span>'}</td>
    <td>${l.duration_ms ?? '—'}</td><td class="muted">${esc((l.error||'').slice(0,120))}</td></tr>`).join('') || emptyRow(5);
}

// ---------- 初始化 ----------
function init(){
  initTabs();
  renderOverview();
  fillSelect('papers-only', [['has','只看有证据'],['none','只看无证据']], '全部代表作');
  bindSelect('papers-only', () => renderPapers());
  fillSelect('cit-paper', paperOptions(), '全部代表作'); bindSelect('cit-paper', () => renderCitations());
  fillSelect('cit-source', DATA.sources.map(s => [s,s]), '全部来源'); bindSelect('cit-source', () => renderCitations());
  bindSelect('cit-doc', () => renderCitations()); bindSelect('cit-ev', () => renderCitations());
  bindSelect('doc-status', () => renderDocuments()); bindSelect('doc-ev', () => renderDocuments());
  fillSelect('paper', paperOptions(), '全部代表作');
  fillSelect('type', Object.entries(TYPE_NAMES).filter(([k]) => DATA.evidence.some(e => e.types.includes(k))), '全部用途');
  fillSelect('sentiment', Object.entries(SENT_NAMES).filter(([k]) => DATA.evidence.some(e => e.sentiment===k)), '全部倾向');
  fillSelect('kind', Object.entries(KIND_NAMES).filter(([k]) => DATA.evidence.some(e => e.evaluation_kind===k)), '全部评价类型');
  fillSelect('verified', DATA.verification_statuses.map(s => [s,s]), '全部核验状态');
  ['paper','type','sentiment','kind','verified'].forEach(id => bindSelect(id, v => { evState[id] = v; evState.page = 1; renderEvidence(); }));
  $('#q').addEventListener('input', e => { evState.q = e.target.value; renderEvidence(); });
  $('#chip-incl').addEventListener('click', () => { evState.included = !evState.included; $('#chip-incl').classList.toggle('on'); renderEvidence(); });
  $('#prev').addEventListener('click', () => { evState.page -= 1; renderEvidence(); });
  $('#next').addEventListener('click', () => { evState.page += 1; renderEvidence(); });
  fillSelect('stats-paper', paperOptions(), '全部代表作'); bindSelect('stats-paper', () => renderStats());
  bindSelect('gap-kind', () => renderGaps());
  fillSelect('dec-stage', DATA.stages.map(s => [s, STAGE_NAMES[s]||s]), '全部阶段');
  fillSelect('dec-action', DATA.actions.map(a => [a,a]), '全部动作');
  fillSelect('dec-source', DATA.decision_sources.map(s => [s,s]), '全部来源');
  const decMap = {'dec-stage':'stage','dec-action':'action','dec-source':'source'};
  Object.keys(decMap).forEach(id => bindSelect(id, v => { decState[decMap[id]] = v; decState.page = 1; renderDecisions(); }));
  $('#dec-prev').addEventListener('click', () => { decState.page -= 1; renderDecisions(); });
  $('#dec-next').addEventListener('click', () => { decState.page += 1; renderDecisions(); });
  fillSelect('llm-kind', DATA.llm_kinds.map(k => [k,k]), '全部类型');
  bindSelect('llm-kind', () => renderLlm()); bindSelect('llm-hit', () => renderLlm());
  renderPapers(); renderCitations(); renderDocuments(); renderDecisions(); renderLlm(); renderStats(); renderGaps();
  const initial = (location.hash || '').replace('#','');
  showAspect(ASPECTS.some(([k]) => k===initial) ? initial : 'overview');
}
document.addEventListener('DOMContentLoaded', init);
"""


def _load_json(path: Any, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _load_jsonl(path: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not path.exists():
        return items
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                items.append(json.loads(line))
            except ValueError:
                continue
    return items


def _short(value: Any, limit: int = 300) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"


def build_payload(store: RunStore) -> dict[str, Any]:
    """把运行产物整理成前端需要的扁平结构（每个方面一张表）。"""

    evidence = _load_json(store.run_dir / "evidence.json", []) or []
    citations = _load_json(store.run_dir / "candidate_citations.json", []) or []
    papers = _load_json(store.run_dir / "representative_papers.json", []) or []
    claims = _load_json(store.run_dir / "claims.json", []) or []
    gaps = _load_json(store.run_dir / "gaps.json", []) or []
    documents = _load_json(store.run_dir / "documents.json", []) or []
    works = {w.get("paper_id"): w for w in (_load_json(store.run_dir / "citing_works.json", []) or []) if w.get("paper_id")}
    authors = {a.get("author_id"): a for a in (_load_json(store.run_dir / "authors.json", []) or []) if a.get("author_id")}
    verifications = _load_json(store.run_dir / "scholar_verification.json", []) or []
    decisions = _load_jsonl(store.run_dir / "decision_log.jsonl")
    tool_calls = _load_jsonl(store.run_dir / "tool_calls.jsonl")
    llm = _load_jsonl(store.run_dir / "llm_responses.jsonl")
    manifest = _load_json(store.run_dir / "run_manifest.json", {}) or {}
    coverage = _load_json(store.run_dir / "coverage.json", {}) or {}

    citation_index = {c.get("citation_id"): c for c in citations}
    paper_index = {p.get("paper_id"): p for p in papers}
    document_index = {d.get("document_id"): d for d in documents}

    evidence_rows = []
    for item in evidence:
        citation = citation_index.get(item.get("citation_id")) or {}
        work = works.get(citation.get("citing_paper_id") or "") or {}
        paper = paper_index.get(citation.get("cited_paper_id") or "") or {}
        document = document_index.get(item.get("document_id")) or {}
        evidence_rows.append(
            {
                "evidence_id": item.get("evidence_id"),
                "citation_id": item.get("citation_id"),
                "document_id": item.get("document_id"),
                "paper_id": citation.get("cited_paper_id") or "",
                "paper_title": paper.get("title") or "",
                "citing_title": work.get("title") or citation.get("citing_paper_id") or "",
                "citing_url": (work.get("doi") and f"https://doi.org/{work['doi']}") or "",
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
                "included": bool(item.get("included")),
                "reason": item.get("reason"),
            }
        )

    evidence_by_citation: dict[str, int] = {}
    evidence_by_document: dict[str, int] = {}
    for row in evidence_rows:
        if row["verification_status"] != "verified" or not row["document_id"]:
            continue
        key = row["citation_id"] or ""
        evidence_by_citation[key] = evidence_by_citation.get(key, 0) + 1
        doc_key = row["document_id"] or ""
        evidence_by_document[doc_key] = evidence_by_document.get(doc_key, 0) + 1

    citation_rows = []
    for c in citations:
        citing_id = c.get("citing_paper_id") or ""
        work = works.get(citing_id) or {}
        paper = paper_index.get(c.get("cited_paper_id") or "") or {}
        citation_rows.append(
            {
                "citation_id": c.get("citation_id"),
                "paper_id": c.get("cited_paper_id") or "",
                "paper_title": paper.get("title") or "",
                "citing_paper_id": citing_id,
                "citing_title": work.get("title") or "",
                "source": c.get("source") or "",
                "has_document": any(d.get("paper_id") == citing_id for d in documents),
                "evidence_count": evidence_by_citation.get(c.get("citation_id") or "", 0),
            }
        )

    document_rows = [
        {
            "document_id": d.get("document_id"),
            "paper_id": d.get("paper_id"),
            "paper_title": (works.get(d.get("paper_id") or "") or {}).get("title") or "",
            "parse_status": d.get("parse_status") or "",
            "parser": d.get("parser") or "",
            "url": d.get("url") or "",
            "local_path": d.get("local_path") or "",
            "evidence_count": evidence_by_document.get(d.get("document_id") or "", 0),
        }
        for d in documents
    ]

    paper_rows = []
    for p in papers:
        pid = p.get("paper_id")
        related = [row for row in evidence_rows if row["paper_id"] == pid]
        paper_rows.append(
            {
                "paper_id": pid,
                "title": p.get("title") or "",
                "year": p.get("year"),
                "candidate_count": sum(1 for c in citation_rows if c["paper_id"] == pid),
                "document_count": len({row["citing_paper_id"] for row in citation_rows
                                       if row["paper_id"] == pid and row["has_document"]}),
                "evidence_count": len(related),
                "verified_count": sum(1 for row in related if row["verification_status"] == "verified"),
                "included_count": sum(1 for row in related if row["included"]),
            }
        )

    scholar_rows = []
    for v in verifications:
        author = authors.get(v.get("author_id") or "") or {}
        scholar_rows.append(
            {
                "author_id": v.get("author_id"),
                "name": author.get("name") or v.get("author_id"),
                "title_or_award": v.get("title_or_award"),
                "organization": v.get("organization"),
                "status": v.get("status"),
                "official_url": v.get("official_url"),
                "source_excerpt": v.get("source_excerpt"),
            }
        )

    counts = {
        "papers": len(papers),
        "citations": len(citations),
        "documents": len(documents),
        "evidence": len(evidence_rows),
        "verified": sum(1 for row in evidence_rows if row["verification_status"] == "verified"),
        "included": sum(1 for row in evidence_rows if row["included"]),
        "scholars": len(verifications),
        "decisions": len(decisions),
        "model_calls": sum(1 for item in llm if not item.get("local_policy")),
    }
    return {
        "run_id": store.run_id,
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "manifest": manifest,
        "coverage": coverage,
        "counts": counts,
        "papers": paper_rows,
        "citations": citation_rows,
        "documents": document_rows,
        "evidence": evidence_rows,
        "scholars": scholar_rows,
        "gaps": gaps,
        "claims": claims,
        "decisions": decisions,
        "tool_calls": [
            {
                "step": t.get("step"),
                "tool": t.get("tool"),
                "arguments": t.get("arguments"),
                "ok": t.get("ok"),
                "error": t.get("error"),
                "data": _short(t.get("data"), 400),
            }
            for t in tool_calls
        ],
        "llm": [
            {
                "kind": item.get("kind"),
                "cache_hit": bool(item.get("cache_hit")),
                "local_policy": bool(item.get("local_policy")),
                "duration_ms": item.get("duration_ms"),
                "error": item.get("error"),
            }
            for item in llm
        ],
        "sources": sorted({c["source"] for c in citation_rows if c["source"]}),
        "stages": sorted({d.get("stage") for d in decisions if d.get("stage")}),
        "actions": sorted({d.get("action") for d in decisions if d.get("action")}),
        "decision_sources": sorted({d.get("decision_source") for d in decisions if d.get("decision_source")}),
        "llm_kinds": sorted({item.get("kind") for item in llm if item.get("kind")}),
        "verification_statuses": sorted({e["verification_status"] for e in evidence_rows if e["verification_status"]}),
    }


def _scholar_rows(payload: dict[str, Any]) -> str:
    rows = []
    for s in payload["scholars"]:
        link = f'<a target="_blank" href="{escape(s["official_url"])}">链接</a>' if s["official_url"] else "—"
        status_cls = "ok" if s["status"] == "verified" else "warn"
        rows.append(
            f"<tr><td>{escape(str(s['name']))}<div class=\"meta\">{escape(str(s['author_id']))}</div></td>"
            f"<td>{escape(str(s['title_or_award'] or '—'))}</td><td>{escape(str(s['organization'] or '—'))}</td>"
            f"<td><span class=\"tag {status_cls}\">{escape(str(s['status']))}</span></td>"
            f"<td>{link}<div class=\"meta\">{escape(str(s['source_excerpt'] or ''))[:300]}</div></td></tr>"
        )
    return "".join(rows) or '<tr><td colspan="5" class="muted">没有核验记录</td></tr>'


def _claim_rows(payload: dict[str, Any]) -> str:
    rows = []
    for c in payload["claims"]:
        ids = "".join(f'<span class="tag">{escape(str(i))}</span>' for i in (c.get("evidence_ids") or [])) or "—"
        rows.append(
            f"<tr><td>{escape(str(c.get('text') or ''))}</td>"
            f"<td><span class=\"tag\">{escape(str(c.get('source') or ''))}</span></td>"
            f"<td>{ids}</td><td>{escape(str(c.get('verification_status') or ''))}</td></tr>"
        )
    return "".join(rows) or '<tr><td colspan="4" class="muted">没有结论</td></tr>'


def render_dashboard(store: RunStore, *, generated_at: datetime | None = None) -> str:
    """渲染单文件交互式 HTML；缺失的产物按空处理。返回写入的路径。"""

    payload = build_payload(store)
    if generated_at is not None:
        payload["generated_at"] = generated_at.strftime("%Y-%m-%d %H:%M UTC")
    payload_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    run_id = escape(store.run_id)
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScholarTrace 证据看板 · {run_id}</title><style>{CSS}</style></head><body>
<header>
  <h1>ScholarTrace 证据看板 <span style="font-weight:400;opacity:.8">· {run_id}</span></h1>
  <p>先选“想看什么”，再用下拉框筛选；每一行都可以点开看原文、位置、理由与来源。</p>
  <div class="topbar">
    <label>运行 <select id="run-select"><option value="{run_id}">{run_id}</option></select></label>
    <label>想看什么 <select id="aspect"></select></label>
    <span style="font-size:12px;opacity:.8">共 {payload['counts']['evidence']} 条原始记录 · {payload['counts']['verified']} 条已核验正文 · {payload['counts']['decisions']} 条决策</span>
  </div>
</header>
<main>
  <nav class="tabs" id="tabs"></nav>

  <div class="pane" id="pane-overview">
    <div class="cards" id="cards"></div>
    <div class="two">
      <section><h2>运行信息</h2><div id="meta"></div></section>
      <section><h2>覆盖率（coverage.json）</h2><div id="coverage"></div></section>
    </div>
  </div>

  <div class="pane" id="pane-papers">
    <section><h2>代表作覆盖</h2>
      <div class="filters"><span class="lbl">筛选</span><select id="papers-only"></select></div>
      <table><thead><tr><th class="nosort">代表作</th><th class="nosort">候选</th><th class="nosort">全文</th><th class="nosort">证据</th><th class="nosort">已核验</th><th class="nosort">纳入</th><th class="nosort">证据/全文</th><th class="nosort"></th></tr></thead>
      <tbody id="papers-body"></tbody></table>
    </section>
  </div>

  <div class="pane" id="pane-citations">
    <section><h2>候选引用 <span class="count" id="cit-count"></span></h2>
      <div class="filters"><span class="lbl">代表作</span><select id="cit-paper"></select>
        <span class="lbl">来源</span><select id="cit-source"></select>
        <span class="lbl">全文</span><select id="cit-doc"><option value="">全部</option><option value="yes">已获取全文</option><option value="no">未获取全文</option></select>
        <span class="lbl">证据</span><select id="cit-ev"><option value="">全部</option><option value="yes">有正文证据</option><option value="no">无正文证据</option></select></div>
      <table><thead><tr><th class="nosort">citation_id</th><th class="nosort">引用论文</th><th class="nosort">被引代表作</th><th class="nosort">来源</th><th class="nosort">全文</th><th class="nosort">证据数</th></tr></thead>
      <tbody id="citations-body"></tbody></table>
      <div class="muted">最多显示前 300 条。</div>
    </section>
  </div>

  <div class="pane" id="pane-documents">
    <section><h2>全文获取与解析 <span class="count" id="doc-count"></span></h2>
      <div class="filters"><span class="lbl">解析状态</span><select id="doc-status"><option value="">全部</option><option value="parsed">parsed</option><option value="failed">failed</option><option value="pending">pending</option></select>
        <span class="lbl">证据</span><select id="doc-ev"><option value="">全部</option><option value="yes">有证据</option><option value="no">无证据</option></select></div>
      <table><thead><tr><th class="nosort">document_id</th><th class="nosort">论文</th><th class="nosort">状态</th><th class="nosort">解析器</th><th class="nosort">证据数</th><th class="nosort">链接</th><th class="nosort">本地路径</th></tr></thead>
      <tbody id="documents-body"></tbody></table>
    </section>
  </div>

  <div class="pane" id="pane-evidence">
    <section><h2>证据筛选</h2>
      <div class="filters">
        <input id="q" type="search" placeholder="搜索原文、标题、上下文…">
        <span class="lbl">代表作</span><select id="paper"></select>
        <span class="lbl">用途</span><select id="type"></select>
        <span class="lbl">倾向</span><select id="sentiment"></select>
        <span class="lbl">评价类型</span><select id="kind"></select>
        <span class="lbl">核验</span><select id="verified"></select>
        <span class="chip" id="chip-incl">只看纳入</span>
        <span class="count" id="count"></span>
      </div>
      <table><thead><tr><th class="nosort">证据</th><th class="nosort">引用论文</th><th class="nosort">代表作</th><th class="nosort">位置</th><th class="nosort">用途</th><th class="nosort">倾向</th><th class="nosort">评价类型</th><th class="nosort">核验</th><th class="nosort">纳入</th></tr></thead>
      <tbody id="rows"></tbody></table>
      <div class="pager"><button id="prev">上一页</button><span id="pageinfo"></span><button id="next">下一页</button></div>
    </section>
  </div>

  <div class="pane" id="pane-stats">
    <section><h2>用途 × 倾向</h2>
      <div class="filters"><span class="lbl">代表作</span><select id="stats-paper"></select></div>
      <div id="stats-cross"></div>
    </section>
    <div class="two">
      <section><h2>按代表作</h2><div id="stats-by-paper"></div></section>
      <section><h2>正面评价类型</h2><div id="stats-kinds"></div></section>
    </div>
  </div>

  <div class="pane" id="pane-scholars">
    <section><h2>引用者身份核验（{payload['counts']['scholars']}）</h2>
      <table><thead><tr><th class="nosort">作者</th><th class="nosort">头衔/奖项</th><th class="nosort">机构</th><th class="nosort">状态</th><th class="nosort">官方来源</th></tr></thead>
      <tbody>{_scholar_rows(payload)}</tbody></table>
    </section>
  </div>

  <div class="pane" id="pane-gaps">
    <section><h2>缺口与失败</h2>
      <div class="filters"><span class="lbl">显示</span><select id="gap-kind"><option value="">全部</option><option value="gaps">证据缺口</option><option value="tools">工具失败</option><option value="llm">模型错误</option></select></div>
      <div id="gaps-body"></div>
    </section>
  </div>

  <div class="pane" id="pane-decisions">
    <section><h2>决策过程 <span class="count" id="dec-count"></span></h2>
      <div class="filters"><span class="lbl">阶段</span><select id="dec-stage"></select>
        <span class="lbl">动作</span><select id="dec-action"></select>
        <span class="lbl">决策来源</span><select id="dec-source"></select></div>
      <table><thead><tr><th class="nosort">步</th><th class="nosort">阶段</th><th class="nosort">动作</th><th class="nosort">来源</th><th class="nosort">理由</th><th class="nosort">看到</th><th class="nosort">产生</th></tr></thead>
      <tbody id="decisions-body"></tbody></table>
      <div class="pager"><button id="dec-prev">上一页</button><span id="dec-pageinfo"></span><button id="dec-next">下一页</button></div>
    </section>
  </div>

  <div class="pane" id="pane-llm">
    <section><h2>模型调用 <span class="count" id="llm-count"></span></h2>
      <div class="cards" id="llm-cards"></div>
      <div class="filters"><span class="lbl">类型</span><select id="llm-kind"></select>
        <span class="lbl">缓存</span><select id="llm-hit"><option value="">全部</option><option value="true">命中</option><option value="false">未命中</option></select></div>
      <table><thead><tr><th class="nosort">#</th><th class="nosort">类型</th><th class="nosort">缓存</th><th class="nosort">耗时(ms)</th><th class="nosort">错误</th></tr></thead>
      <tbody id="llm-body"></tbody></table>
      <div class="muted">最多显示前 200 条；本地规则规划器的 decide 只留痕、不计入模型调用。</div>
    </section>
  </div>

  <div class="pane" id="pane-claims">
    <section><h2>结论与证据回查（{len(payload['claims'])}）</h2>
      <table><thead><tr><th class="nosort">结论</th><th class="nosort">来源</th><th class="nosort">证据</th><th class="nosort">状态</th></tr></thead>
      <tbody>{_claim_rows(payload)}</tbody></table>
    </section>
  </div>
</main>
<script id="payload" type="application/json">{payload_json}</script>
<script>{JS}</script>
</body></html>"""
    path = store.run_dir / "dashboard.html"
    path.write_text(html, encoding="utf-8")
    return path
