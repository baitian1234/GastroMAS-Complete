# GastroMAS 三层临床推理图谱 Schema

本 schema 服务于 BIBM26 方案中的多智能体闭环推理框架。图谱不是疾病百科，而是面向“患者事实证据 -> 中间机制状态 -> 诊断/检查/处理/导诊”的临床推理链。

## 1. 三层定义

### 1.1 Evidence Layer 证据层

定义：患者当前已经出现、已经记录、已经检查到的事实信息。

回答问题：我们现在已经知道了什么？

节点类型：

- `Symptom`：症状，如腹痛、反酸、黑便、呕血、腹泻、便秘、黄疸。
- `NegativeSymptom`：阴性症状，如无发热、无呕吐、无黑便、无体重下降。
- `History`：既往史和家族史，如肝病史、手术史、肿瘤家族史。
- `Medication`：用药史，如 NSAIDs、阿司匹林、抗凝药、PPI。
- `RiskFactor`：危险因素，如饮酒、吸烟、不洁饮食。
- `LabFinding`：实验室指标或异常，如 WBC 升高、CRP 升高、Hb 下降、ALT 升高。
- `ExamFinding`：检查报告文字结论，如阑尾增粗、肠壁增厚、胃镜溃疡。
- `PathologyFinding`：病理结果，如腺癌、异型增生、肉芽肿。
- `Course`：病程信息，如急性起病、慢性反复。
- `PhysicalFinding`：体征/专科查体，如压痛、反跳痛、波动感。

### 1.2 Mechanism Layer 机制层

定义：由多个证据共同归纳出的中间临床状态，是证据和诊断之间的解释桥。

回答问题：这些证据共同说明患者可能处于什么病理生理状态？

节点类型：

- `BleedingState`：消化道出血状态。
- `InflammationState`：炎症活动状态。
- `InfectionState`：感染性过程。
- `MucosalInjuryState`：黏膜损伤/溃疡形成倾向。
- `AcidRelatedState`：胃酸相关刺激状态。
- `HepatocellularInjury`：肝细胞损伤。
- `CholestasisState`：胆汁淤积。
- `ObstructionRisk`：梗阻/狭窄风险。
- `TumorRiskState`：肿瘤风险提示状态。
- `AnemiaNutritionState`：贫血/营养不良状态。
- `AcuteAbdomenRisk`：急腹症风险。
- `LocalAbscessState`：局部脓肿/局部感染状态。
- `OutOfScopeState`：非消化科核心范围状态。

### 1.3 Decision Layer 决策层

定义：系统最终输出或辅助医生判断的临床结论和行动建议。

回答问题：基于当前证据和机制，下一步应该判断什么、排除什么、做什么？

节点类型：

- `Diagnosis`：疾病诊断，如急性阑尾炎、消化性溃疡、炎症性肠病。
- `DifferentialDiagnosis`：鉴别诊断，如肠系膜淋巴结炎、肠结核。
- `RecommendedExam`：推荐检查，如胃镜、肠镜、腹部超声、CRP 检查。
- `Management`：处理建议，如住院观察、急诊处理、外科评估、手术治疗。
- `TriageDepartment`：导诊科室，如消化内科、胃肠外科、肛肠外科、儿外科。
- `RiskLevel`：风险分层。
- `FollowupQuestion`：需要追问的信息。
- `RejectOrRedirect`：转出消化科核心范围。

## 2. 关系类型

### 2.1 Evidence -> Mechanism

- `SUPPORTS`：证据支持某个机制。
- `NEGATES`：阴性证据降低某个机制可能性。
- `CONTRADICTS`：证据与机制或路径冲突。
- `INCREASES_RISK`：证据增加某个机制风险。

### 2.2 Mechanism -> Decision

- `POINTS_TO`：机制指向候选诊断或鉴别诊断。
- `REQUIRES_EXAM`：机制需要进一步检查。
- `RECOMMENDS`：机制推荐处理方式。
- `TRIAGE_TO`：机制建议就诊科室。
- `REDIRECTS_TO`：机制提示超出消化科核心范围。

### 2.3 Decision -> Decision

- `REQUIRES_EXAM`：疾病需要检查确认。
- `RECOMMENDS`：疾病推荐处理方案。
- `TRIAGE_TO`：疾病对应导诊方向。
- `DIFFERENTIAL_WITH`：疾病间需要鉴别。

### 2.4 Evidence -> Decision

只用于高置信直连，严格限制。

- `CONFIRMS`：病理等强证据确认诊断。
- `EMERGENCY_TRIGGER`：危急证据触发急诊处理。
- `DIRECT_SUPPORTS`：高特异证据直接支持诊断。

## 3. 节点字段

```json
{
  "node_id": "唯一ID",
  "name": "标准名称",
  "layer": "Evidence / Mechanism / Decision",
  "type": "节点类型",
  "aliases": ["同义词", "缩写", "口语表达"],
  "description": "医学含义",
  "scope": "消化内科/消化外科/肝胆胰/肛肠/儿外/非消化科",
  "confidence": "high / medium / low",
  "source_records": ["来源 record_id"]
}
```

## 4. 边字段

```json
{
  "source": "起点节点ID",
  "target": "终点节点ID",
  "relation": "SUPPORTS / POINTS_TO / RECOMMENDS 等",
  "weight": 0.0,
  "confidence": "high / medium / low",
  "count": 1,
  "evidence_text": "原文依据片段",
  "source_records": ["来源 record_id"]
}
```

## 5. 离线图谱与在线病例图的边界

离线图谱只使用公开教材/知识文本构建。

医院真实病例只用于在线患者实例图和测试评估，不进入离线图谱，避免“开卷考试”。

在线推理时：

```text
病例文本 -> Evidence Agent 抽取病例证据 -> 对齐 Evidence 节点
        -> Mechanism Agent 激活机制节点 -> Diagnosis Agent 扩展决策节点
        -> Critic Agent 审查跳步、冲突和证据不足
```
