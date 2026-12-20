# 代表作归属与证据质量改造验证

2026-12-20，py311。最终运行 quality-1220-fresh04 对应 8ac5dfc，原始输出位于本地 outputs/runs/quality-1220-fresh04/。本次只比较独立运行的观测结果，论文集合与实时服务可用性均有变化，无法归因于单一改动。

## 复现

从仓库根目录运行，配置模型凭据后使用新 ID。旧运行只由离线比较工具读取。不要把本地凭据或运行日志上传至公共仓库。

~~~powershell
$id = "quality-" + (Get-Date -Format "yyyyMMdd-HHmmss")
python -m scholartrace.cli research --config configs/autonomous_p0.yaml --policy llm --classification-mode llm --run-id $id
python scripts/audit_llm.py --unseeded "outputs/runs/$id"
python scripts/compare_quality.py outputs/runs/p0-20261220-1107 "outputs/runs/$id"
~~~

比较脚本需要两轮本地原始目录。只传一个目录可核算单轮。最终运行 deepseek-chat 严格 LLM 规划及分类，开启规则校验、上下文和反思，107 步、205 次模型调用。未指定作品、复查论文或引用者，无历史候选快照、模型响应缓存或断点。审计确认空状态、独立 PDF 目录、模型选篇与选文，errors 为空。

## 各轮结果

|指标|旧运行 1107|fresh02|fresh04|
|---|---:|---:|---:|
|试读尝试|45|80|75|
|候选引用关系|480|321|270|
|含检索线索的候选|0|48|72|
|署名未知|272 (56.7%)|100 (31.2%)|36 (13.3%)|
|未发现共同署名|192|182|183|
|正式全文去重|32|32|31|
|有可核短引的论文|28|23|26|
|核验短引|57|26|33|
|身份资料通过|9|5|9|
|原始纳入的后续论文|1|0|0|
|知名作者参与且确认实质正向|0|0|0|

旧运行唯一案例 R-GAT 的目标作者署名与同期履历冲突，暂缓归属后，旧运行可稳妥归给教师的支持也是 0。署名可比性提高，不能证明实质引用发现率提高。未发现共同署名不等同于机构独立。零例仅限所读材料。

- fresh01 在共享引用引发跨组额度冲突后失败。展示候选前现已检查每个关联组可用名额。
- fresh02 通过审计，但两篇综述占去 16 篇阅读预算。新增摘要自述与作品类型检查，保留缺摘要状态。
- fresh03 主流程显示完成，独立审计发现一篇只有两份直接关联全文，未验收。修复同标题跨来源误计，标题只允许合并去重，不能增加已读关系。
- fresh04 使用修复后的代码从头运行，正式全文每篇上限 8，最低 3，全局最低 12。四篇各关联 8 份，跨组共享一份。31 份哈希一致，33 条短引经字符规范化逐页命中，另有 15 条材料不足。25 位引用者中 9 位身份资料核验通过，职位、头衔及其来源需分别看待。ev-0015 关联的 AAAI Fellow 线索来自 Wikidata，正文属背景提及，无个人评价依据。

## 最终轮明细

按[交大教师履历](https://www.cs.sjtu.edu.cn/jiaoshiml/wangrui.html)对照目标作者本人的论文署名。188 条记录中 71 条匹配，96 条冲突，12 条无机构，9 条超出配置履历年份。后三类暂缓，不能断言均为同名。新对象需配置自己的 career，未提供履历时仍按作者 ID 发现作品。匹配只能降低误收风险。四篇均有 NICT 署名线索，均集中于机器翻译，研究方向覆盖有限。

|代表作|候选|署名未知|可回查短引|
|---|---:|---:|---:|
|Instance Weighting for Neural Machine Translation Domain Adaptation|120|12|12|
|Neural Machine Translation with Source Dependency Representation|77|12|6|
|Unsupervised Neural Machine Translation With Cross-Lingual Language Representation Agreement|36|1|6|
|Reference Language based Unsupervised Neural Machine Translation|37|11|9|

OpenAlex 281、Semantic Scholar 265、OpenCitations 4 条，合计 550 条，按代表作去重移除 219 条，剩 331 条，筛选 270 条。arXiv 直接返回引用关系 0 条，提供 13 份正式 PDF。第四组意图请求 HTTP 429，同轮试读提供 3 条检索线索。试读线索只用于选篇和阅读优先级，必须由模型再次选择并核对正文。

ev-0009 对 Wang 等人同年工作的描述无法可靠归给目标方法。ev-0022 是综述描述被引作者如何使用第三方方法，不能据此宣称该综述扩展了代表作。原始证据保留，均未计入。不因未找到正向评价而撤换代表作。
