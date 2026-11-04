---
name: graph-reasoning
description: Use when Nexent has structured case evidence ready for a new reasoning round or a Critic request to revise a stage.
---

# S2 图谱推理

按以下顺序调用，工具参数直接使用 body 字段，无 `body` 包装：

启动前从部署上下文取得 `kg_version`，不要猜测；该值由部署者读取 `/health/ready` 后配置。`input_gaps` 留在 Nexent 上下文供后续审查，不添加到 API 不接受的字段中。

1. `M2graph_engine_map_evidence_nodes`：传完整病例证据、唯一 `request_id` 和指定 `kg_version`，保存返回的 `run_id/revision`。
2. `M2graph_engine_expand_reasoning_paths`：`source_layer=Evidence,target_layer=Mechanism`，检查候选与来源。
3. `M4cross_layer_reasoning_infer_cross_layer`：使用同一层对、`expected_revision` 和新 `request_id`，保存机制状态及新的 revision。
4. 再次调用 M2 查询：`source_layer=Mechanism,target_layer=Decision`。
5. **再次调用同一个 M4 Tool**，用 M→D 层对和最新 revision。第二阶段使用后端保存的机制与原始证据依赖，不能用自由文本替代中间状态。

同一轮固定 `kg_version`。传输重试复用相同请求 ID 和完整请求体；遇到 `REVISION_CONFLICT` 先用 `M3critic_verification_get_case_run` 读取状态，不覆盖其他更新。

Critic 要求修订时，将意见放入 `feedback`，从受影响阶段重新调用 M4；重做 E→M 后还需重做 M→D 和审查。用户补充了新证据时返回 S1 并建立新轮次，不复用旧机制。最终将完整 run 交给 S3；候选与排序分数不是确诊或校准概率。
