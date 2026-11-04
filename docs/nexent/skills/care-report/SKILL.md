---
name: care-report
description: Use when Nexent has reviewed the current reasoning round and is ready to present an auxiliary clinical report.
---

# S5 辅助诊断报告

从最后有效轮次取得病例事实、两阶段结果、完整路径、来源、Critic 结论和缺口。正文依次写：资料摘要、候选判断及依据、反对证据与不确定性、待核对事项、下一步建议、来源与运行版本。

先合并 Nexent 任务上下文 `input_gaps` 与本轮 M3 缺口。若没有有效推理轮次（例如全部输入待 OCR 或影像模型不可用），只说明已收到哪些资料、哪些尚不可读、尚未执行推理及需要补充什么；不生成候选诊断、不声称已完成 Critic 审查。

保持观察事实、机制假设和候选决策的身份区别。每项判断能沿 E→M→D 回到原始证据。引用实际返回的教材章节/页码；人工规则支持明确标为规则映射，缺少页码时不补造。

`kg_only` 输出写为图谱关联候选，不能写作模型已确诊；Critic 不允许结论或仍需医生复核时保留这个状态。原始影像模型未配置、扫描页未 OCR、未映射信息和已停止的追问均列入限制。

报告由 Nexent 生成，不调用不存在的报告 API，不输出 API 密钥、内部审计字段或原始模型隐藏推理。
