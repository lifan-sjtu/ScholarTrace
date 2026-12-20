"""Create a self-contained offline classroom viewer from a completed or explicitly partial run."""
import argparse
import html
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit


def make(folder, output):
    def read(name):
        return json.loads((folder / (name + ".json")).read_text(encoding="utf8"))

    manifest = read("run_manifest")
    state = read("checkpoint")["state"]
    papers = state["representative_papers"]
    decisions = state["decisions"]
    links = {c["citation_id"]: c for c in state["candidate_citations"]}
    docs = {doc["document_id"]: doc for doc in state["documents"] if doc["parse_status"] == "parsed"}
    selections = read("selection_decision")["decision"].get("reasons", {})
    recall = read("recall")
    sources = Counter()
    for row in recall.values():
        sources.update(row["raw"])
    evidence = []
    for e in state["evidence"]:
        if e["verification_status"] != "verified":
            continue
        c = links[e["citation_id"]]
        doc = docs[e["document_id"]]
        url = doc.get("url") or ""
        if urlsplit(url).scheme != "https":
            url = ""
        evidence.append([c["cited_paper_id"], c["citing_title"], e["evidence_id"], e["page"],
                         e["quote"], e["reason"], e["citation_types"], e["included"], url, c["team_relation"]])
    data = {
        "papers": [[p["paper_id"], p["title"], p["year"], selections.get(p["paper_id"], ""),
                    sum(c["cited_paper_id"] == p["paper_id"] for c in links.values()),
                    len({d["paper_id"] for d in docs.values()} &
                        {c["citing_paper_id"] for c in links.values() if c["cited_paper_id"] == p["paper_id"]})]
                   for p in papers],
        "steps": [[a["decision_id"], a["action"], a["reason"], a["arguments"]] for a in decisions],
        "ev": evidence, "raw": sources, "docs": len(docs), "links": len(links),
        "unique": sum(r["unique"] for r in recall.values()), "people": len(state["verifications"]),
        "passed": sum(v["status"] == "verified" for v in state["verifications"]),
    }
    status = "已完成" if manifest["status"] == "completed" else "阶段记录，未完成"
    payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    page = PAGE.replace("@RUN@", html.escape(manifest["run_id"])).replace("@STATUS@", status)
    output.write_text(page.replace("@DATA@", payload), encoding="utf8")


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ScholarTrace 课堂演示</title>
<style>
*{box-sizing:border-box}body{background:#f4f7f9;color:#173449;font:18px/1.6 "Microsoft YaHei",sans-serif;
max-width:1160px;margin:0 auto;padding:3vh 4vw}header,nav,.line{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between}small{color:#496374}h1{font-size:28px;margin:0}h2{font-size:24px;margin:12px 0}
section{background:white;border:1px solid #d4e2e6;padding:24px;margin-top:16px;border-radius:12px}
button,select,input{font:inherit;max-width:100%;padding:7px 14px;border:1px solid #c6d8da;
border-radius:6px;color:#174257;background:white}button{cursor:pointer}button:hover,button[aria-pressed=true]{
background:#08665f;color:white}nav{margin:20px 0}article{padding:14px 0;border-top:1px solid #dce5eb}
b,a{color:#056860}blockquote{margin:12px 0;padding:14px 18px;background:#edf6f5;border-left:4px solid #08736c;
font:21px/1.5 Georgia,serif}p{margin:10px 0}#detail,article{overflow-wrap:anywhere}input[type=range]{width:100%}
summary{cursor:pointer}#metrics{margin:16px 0}button:disabled{opacity:.5}progress{width:50%;accent-color:#08736c}
</style><header><h1>ScholarTrace　引用证据复盘</h1><small>本地运行记录　@STATUS@<br>@RUN@</small></header>
<nav><button>1　代表作</button><button>2　多源召回</button><button>3　原文核查</button>
<button>4　决策回放</button></nav><div id="metrics"></div><section id="detail"></section>
<p><small>离线展示已保存的真实记录，不发起模型调用。打开论文原文需要联网。作者名单无重叠不能证明机构独立。</small></p>
<script>
const d=@DATA@,area=document.querySelector('#detail'),tabs=[...document.querySelectorAll('nav button')]
const labels={background:'背景介绍',comparison:'实验比较',method_adoption:'方法采用',method_extension:'方法扩展',
dataset_reuse:'数据复用',other:'其他',positive_evaluation:'正面评价'}
const action={verify_author:'核对学者',select_papers:'选取代表作',collect_citations:'收集引用',
find_open_version:'获取开放全文',review_document:'复核正文',classify_citation:'判断引用类型',
verify_scholar:'核验引用者',finish:'申请结束'}
function el(parent,tag,value){const n=document.createElement(tag);n.textContent=value;parent.append(n);return n}
function btn(parent,name,fn){const n=el(parent,'button',name);n.onclick=fn;return n}
function line(parent){const a=el(parent,'div','');a.className='line';return a}
document.querySelector('#metrics').textContent=d.papers.length+' 篇代表作　'+d.links+' 条候选关系　'+d.docs+
' 篇不同全文　'+d.ev.length+' 条可核短引　'+d.passed+' / '+d.people+' 条身份记录通过程序核验'
function show(i,pid=''){
 tabs.forEach((t,k)=>t.setAttribute('aria-pressed',i===k));area.replaceChildren()
 if(i===0){
 el(area,'h2','模型选中的论文及其依据')
 for(const [id,title,year,why,count,docs] of d.papers){
 const a=el(area,'article','');el(a,'strong',title+' ('+year+')')
 const l=line(a);el(l,'span',count+' 条候选关系，关联 '+docs+' 篇已读全文')
 btn(l,'查看引用原句',()=>show(2,id));const whybox=el(a,'details','');el(whybox,'summary','查看模型原始理由')
 el(whybox,'p',why)
 }}
 if(i===1){
 el(area,'h2','各来源返回的引用记录')
 const sum=Object.values(d.raw).reduce((a,b)=>a+b,0)
 for(const [k,n] of Object.entries(d.raw)){
 const a=line(area),b=el(a,'progress','');b.max=Math.max(...Object.values(d.raw),1);b.value=n
 el(a,'span',({semantic_scholar:'Semantic Scholar',openalex:'OpenAlex',opencitations:'OpenCitations',arxiv:'arXiv'})[k]||k);el(a,'b',n+' 条')
 }
 el(area,'p','原始记录 '+sum+' 条，去重和过滤后 '+d.unique+' 条，筛选后 '+d.links+' 条。')
 el(area,'small','不同代表作可能由同一篇后续论文引用，因此候选关系数和不同论文数应分别统计。')
 }
 if(i===2){
 const select=el(area,'select','');select.add(new Option('全部代表作',''))
 for(const p of d.papers)select.add(new Option(p[1],p[0]));select.value=pid
 const l=line(area),q=el(l,'input','');q.placeholder='搜索证据编号或原文'
 const type=el(l,'select','');type.add(new Option('全部类型',''))
 for(const k of new Set(d.ev.flatMap(e=>e[6])))type.add(new Option(labels[k]||k,k))
 const list=el(area,'div','')
 function draw(){list.replaceChildren()
 const rows=d.ev.filter(e=>(!select.value||e[0]===select.value)&&(!type.value||e[6].includes(type.value))
 &&(e[1]+e[2]+e[4]).toLowerCase().includes(q.value.trim().toLowerCase()))
 el(list,'p','共 '+rows.length+' 条可核短引')
 for(const [id,t,k,page,quote,why,types,yes,url,team] of rows){
 const a=el(list,'article','');el(a,'b',k+'　PDF 第 '+page+' 页　'+types.map(k=>labels[k]||k).join('、')+
 (yes?'　纳入正向结论':'　未纳入正向结论'))
 el(a,'h2',t);el(a,'small','引用了 '+d.papers.find(p=>p[0]===id)[1]);el(a,'blockquote',quote)
 el(a,'p',why);el(a,'small',({disjoint:'未发现共同署名',unknown:'署名待核',shared_author:'有共同作者',
 target_author:'目标学者参与'})[team]||team)
 if(url){const link=el(a,'a','　查看原文');link.href=url.split('#')[0]+'#page='+page;link.target='_blank';link.rel='noopener noreferrer'}
 }}select.onchange=type.onchange=q.oninput=draw;draw()
 }
 if(i===3){
 const range=el(area,'input','');range.type='range';range.min=0;range.max=d.steps.length-1;range.value=0
 const controls=line(area),body=el(area,'div','')
 function go(j){range.value=j;const n=+range.value,[id,k,why,args]=d.steps[n];body.replaceChildren()
 el(body,'h2',(n+1)+' / '+d.steps.length+'　'+(action[k]||k));el(body,'p',why);el(body,'small',id+'　'+JSON.stringify(args))}
 btn(controls,'上一步',()=>go(+range.value-1));btn(controls,'下一步',()=>go(+range.value+1))
 for(const k of ['select_papers','review_document','verify_scholar','finish']){
 const j=d.steps.findIndex(s=>s[1]===k);if(j>=0)btn(controls,action[k],()=>go(j))}
 range.oninput=()=>go(range.value);go(0)
 }}
tabs.forEach((t,i)=>t.onclick=()=>show(i));show(0)
</script></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    make(args.run, args.output)
