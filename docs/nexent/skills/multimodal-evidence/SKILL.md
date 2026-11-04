---
name: multimodal-evidence
description: Use when Nexent receives chest-related case text, reports, images, or answers to follow-up questions.
---

# S1 多模态证据整理

先用 `M1case_data_extract_text` 取得文字、页码和区间；医学影像用 `M1case_data_infer_images`。模型未配置、扫描页待 OCR 或资料未读取时，记录缺口，不补造所见。

将读取失败的来源 ID、原因及待 OCR 页码保存在 **Nexent 任务上下文 `input_gaps`**。这是独立上下文，不是 Evidence，不传作 M2 的额外 JSON 字段；S3/S5 必须读取它。初始 `kg_version` 从部署者配置的变量取得，该变量来自服务 `/health/ready`。

形成 `case_text` 与 `evidence`。每项含 `evidence_id,name,polarity,source_span,source_id`；影像项还含 `source_type=image,model_version`，必须直接引用 M1 返回的所见和已登记来源。病例原文与观察事实保留，解释可用中文，图谱名称使用可匹配的英文规范名或中文别名。机制与诊断猜测不放入 Evidence。

`source_span` 是病例文字的真实片段。保留否定、不确定性；重复片段用 Unicode `source_start/source_end` 消歧，不裁掉否定词后将其当成阳性。影像所见的文字、极性、来源和模型版本来自 M1 回执，不由整理模型填造。

输出给 S2：`case_id,kg_version,case_text,evidence`；补问更新附 `parent_run_id`，同时提供完整更新状态。接口错误先处理，不能以空结果假定步骤成功。

M2 容量为 32,000 字符病例文字、80 项证据、每项原文 2,000 字符。M1 提取上限更大；超出 M2 容量时先与用户收窄本轮资料范围，在 `input_gaps` 标出未纳入部分，不静默截断，也不把未纳入资料称作已审查。

没有任何有效 evidence 时，先请求可读资料或用户描述；用户停止后交给 S5 的“没有有效轮次”分支，不构造空的推理记录。
