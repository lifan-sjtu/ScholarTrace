# 四篇自主调查与 PDF 复用

在仓库根目录执行以下 PowerShell 命令。使用新的运行编号，在本机 .env 配置模型服务。真实运行会产生网络和模型调用。

~~~powershell
conda activate py311
python -m pip install -e ".[dev]"
$env:SCHOLARTRACE_REUSE_PDFS = "1"
$id = "course-four-" + (Get-Date -Format "yyyyMMdd-HHmmss")
python -m scholartrace.cli research --config configs/course_four.yaml --policy llm --classification-mode llm --run-id $id
python scripts/audit_llm.py --unseeded "outputs/runs/$id"
~~~

每篇代表作的目标是 15 至 20 篇引用全文，四篇合计至少 60 篇不同论文。预检会优先寻找六篇可供选择的作品。若希望减少预检耗时，可将 run.selection.feasibility.probe_per_paper 调为 4，按小样本估算开放全文供给。小样本可能高估供给，最终覆盖仍须看正式核查结果。

默认关闭跨运行 PDF 复用。环境变量设为 1 后，程序从同一输出根目录中其他运行的 documents.json 索引已解析文件。等本次实时检索取得相同的 HTTPS 地址后，检查文件大小、PDF 标记和原始 SHA-256。命中后将字节复制到本次独立目录，重新解析，重新核对引用对象，模型重新分类。缺失或摘要不一致时走正常下载。复用只证明文件和先前保存的副本相同，不能保证线上没有更新。如需获取当前版本，请改设为 0。只在受信任的本机输出目录使用此功能。

pdf_reuse.jsonl 记录复用事件，按 sha256 去重得到复用文件数。预检可能涉及未入选作品，正式复用全文数单独取该摘要集合与 documents.json 的交集。预检阶段同一文件可能多次出现，不能把复用次数直接解释成节省的秒数。候选快照、断点与模型响应缓存不参与复用。
