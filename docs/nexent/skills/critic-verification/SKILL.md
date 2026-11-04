---
name: critic-verification
description: Use when both cross-layer stages have completed and Nexent must decide whether to ask, revise, or prepare a report.
---

# S3 审查与来源核查

先用 `M3critic_verification_get_case_run` 读取本轮。确认两个阶段存在且绑定同一轮次和图谱版本。

调用 `M3critic_verification_verify_support` 核对路径和来源，再用最新 revision 调用 `M3critic_verification_critic_review`。读取 `M3critic_verification_need_more_info` 与 `M3critic_verification_get_missing_info`。

把 M3 返回的缺口与 Nexent 上下文中的 `input_gaps` 合并。后端只审查已经提交的病例状态，不知道尚未读取的文档/影像；即使其 `can_conclude=true`，也不能因此抹掉输入侧缺口。

结构合法、来源存在只说明可回查，不等于医学正确。保留 SCHEMA-only 支持、未映射证据、未读取资料和模型不确定性。机制是推断，不能当成患者事实；`kg_only` 候选必须交给医生复核。

有具体病例缺口时交给 S4；需要修订推理时将意见交给 S2 重做受影响阶段及下游。没有补问项但仍需医生复核时，不为满足一个布尔值而无限追问。满足总控停止条件后交给 S5，保留尚未解决的问题。
