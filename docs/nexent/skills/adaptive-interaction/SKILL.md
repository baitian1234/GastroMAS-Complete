---
name: adaptive-interaction
description: Use when the current Critic result contains case-information gaps that the user can answer.
---

# S4 自适应追问

根据 M3 返回的缺失项和目的，选择当前最影响判断、用户可以回答的问题。区分“缺少病例信息”和“需要医生复核”；后者不自动转成更多问题。

由 Nexent 与用户交互。回答保持原义，保留“没有”“不清楚”等极性和不确定性，再交回 S1。S1/S2 用完整更新的病例证据和旧 `run_id` 作为 `parent_run_id` 创建新轮次，从映射开始重跑。

总控 Agent 维护轮数、时间和用户停止意愿；达到配置上限、用户停止或没有新的有效信息时结束补问，转 S5 明确列出未解决缺口。不要声称后端已经自动执行交互或报告生成。
