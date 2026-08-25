# 医生电子病历、患者结果预约与选项多选改造设计

> 日期：2026-08-24
>
> 状态：交互与技术方向已确认；2026-08-25 最终扩展为同院 22 个普通预约科室
>
> 范围：网页医生端病例正文、网页患者端结果与预约、网页患者端选项题多选呈现

## 1. 背景

当前网页已经具备患者问诊、系统分析、医生接诊、医生诊疗记录、账号认证和内部病例分配等主链路。本次改造不重建这些能力，而是在现有架构上完成三个有明确边界的变化：

1. 医生端保留现有现代化工作台外壳，只把病例正文改成医院常见的结构化电子病历形式；
2. 患者完成分析后，明确看到建议就诊科室、推荐医生及其未来三天可选时间，并能完成一次预约；
3. 患者追问中的有选项问题统一允许多选，但不修改追问轮数、停止机制或模型状态机。

需求方提供的医生资料来源为福建省妇幼保健院公开页面。目录仅收录该院真实公开的正式临床科室与医生，医生数量按公开名单动态确定，不强行每科四人，也不在运行时抓取第三方网页。最终范围为 22 个普通预约科室：

- [小儿外科](https://www.haodf.com/hospital/686/keshi/14253/tuijian.html?type=keshi)；
- [小儿科](https://www.haodf.com/hospital/686/keshi/14248/tuijian.html?type=keshi)；
- [儿童保健科](https://www.haodf.com/hospital/686/keshi/13436/tuijian.html?type=keshi)；
- [新生儿科](https://www.haodf.com/hospital/686/keshi/13434.html)；
- [妇科](https://www.haodf.com/hospital/686/keshi/13713/tuijian.html?type=keshi)。
- [产科](https://www.haodf.com/hospital/686/keshi/13704/tuijian.html?type=keshi)；
- [生殖中心](https://www.haodf.com/hospital/686/keshi/5306249531.html)；
- [遗传与优生门诊](https://www.haodf.com/hospital/686/keshi/61956/tuijian.html?type=keshi)；
- [甲状腺、乳腺外科](https://www.haodf.com/hospital/686/keshi/116480.html)；
- [整形外科](https://www.haodf.com/hospital/686/keshi/108976.html)。
- [产前诊断中心](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93131.html)、[儿童肾脏病中心](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93135.html)、[小儿耳鼻喉科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93144.html)；
- [儿童心外科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93137.html)、[儿童胸外科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93139.html)、[小儿骨科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93133.html)；
- [泌尿外科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_93143.html)、[男科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_29374.html)、[眼科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_29380.html)；
- [口腔综合科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_29381.html)、[中医科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_29372.html)、[针灸科](https://www.youlai.cn/yyk/hospindex/746/departmentindex_29377.html)。

公开科室索引没有提供足以建立同院正式“消化内科、普通外科、胃肠外科、肝胆外科、肛肠外科”医生目录的证据。这五个 canonical code 继续用于正确表达模型导诊结果，但不展示其他医院医生、不拿同院儿科医生补位。消化、呼吸、营养、肾脏等只能作为同院医生的公开擅长方向，不能被包装成医院正式科室。

2026-08-25 以前章节中的“五个科室/二十位医生”和中间讨论的“十个科室”是历史实施记录；最终验收标准以“22 个同院普通预约科室、公开名单中可核验的医生”为准。急诊科和重症医学科只参与特殊安全路由，不开放普通预约；麻醉科、超声科、影像科、病理科、检验科、药剂科等医技/支持科室不伪装成普通临床医生预约。

## 2. 设计目标

### 2.1 医生端

- 让医生在一个结构统一、信息密度适中的电子病历正文中查看患者信息、主诉、现病史、问诊记录、系统拟诊和建议诊疗项目；
- 等待接诊、接诊中、已完成三种状态使用同一份病历骨架，避免状态切换后信息位置大幅变化；
- 保留现有顶部导航、左侧患者队列、状态按钮、证据抽屉、接诊操作和诊疗记录能力；
- 清楚区分“系统拟诊”和“医生最终结论”，不让系统建议看起来像医生已确认的正式诊断。

### 2.2 患者端

- 我方负责从患者累积病史到最终建议科室的完整导诊能力，包括模型/KG 输出约束、科室规范化和多主诉验证；
- 分析结果首先明确显示具体建议科室；
- 在非急症、科室可映射、已配置目录且未来三天有剩余号源时展示推荐医生；三天均没有剩余号源时显示稳定空状态；
- 医生卡片说明姓名、职称、科室、擅长方向和匹配理由；“未来三天排班”折叠按钮使用上下箭头表达状态，点击后按日期展示三天排班，无号日期明确显示“暂无号源”；
- 推荐医生不设四人的数据上限；首屏显示排序最靠前的四位，超过四位时提供“查看全部推荐医生”；
- 预约结果可刷新恢复，且不会与内部病例派单相互污染；
- 页面不展示“Demo”“模拟”“非真实号源”“不会进入真实系统”等说明文字，整体按完整预约体验呈现；
- 继续保留既有医疗安全提示，避免把系统分析描述为替代医生面诊。

### 2.3 追问选项

- 只要模型返回选项，就统一用复选框呈现，允许患者同时选择多个症状；
- 选项数量继续由模型动态给出，前端不假设固定数量；
- 自由文本和语音回答保持不变；
- 不介入合作者负责的动态追问轮数、患者主动停止和模型结束判断。

### 2.4 已确认视觉基准

本项目只使用两个已确认效果稿作为人工视觉对照。后续讨论和验收统一使用下列稳定标识，不再使用“第几版”这种可能混淆的叫法：

| 稳定标识 | 已确认来源 | 含义 |
|---|---|---|
| `VIS-DOCTOR-EMR-V1` | [已归档医生端效果稿](./assets/2026-08-24-doctor-emr-v1.png)，来自本任务附件 `codex-clipboard-9faeb332-6e79-443d-86a9-5dced1433187.png`，需求方与合作者最终选定的医生端第一版 | 医生电子病历正文 |
| `VIS-PATIENT-BOOKING-V1` | [已归档患者端效果稿](./assets/2026-08-24-patient-booking-v1.png)，来自本任务附件 `codex-clipboard-70c7c3b2-5f30-4325-8449-7c4bd31a820a.png`；与 2026-08-24 19:25（Asia/Shanghai）打开“患者结果与医生预约”的浏览器记录一致，且需求方已确认 | 患者分析结果与医生号源预约页 |

两个视觉基准的实现含义为：

1. **医生端第一版电子病历稿**：保留现有现代化顶部导航、左侧患者队列和操作按钮，只把中间正文改成白底、细边框、明确标签列的电子病历，包含患者信息、主诉、现病史、问诊记录、系统拟诊和建议诊疗项目；
2. **患者结果预约稿**：先展示分析结果和具体建议科室，再展示匹配的医生卡片、擅长标签、点击展开的未来三天排班和预约确认，不出现 Demo 或非真实号源说明。

两张已确认效果稿均已按上述相对路径归档，后续实现应同时对照本节的文字约束和对应截图。两张截图只用于结构、层级、间距和可读性的人工对照，不转成截图 hash、像素 baseline 或新的发布 gate。

## 3. 非目标

本次不做以下事项：

- 不把医生端外围导航、按钮和工作台整体改成老式医院软件风格；
- 不删除或替换现有医生端安全提示、认证、权限、修订、审计、ETag、自动保存和冲突处理；
- 不建设医院级排班系统，不做医生停诊、加号、号源池、排班后台、取消、改约、支付或短信通知；
- 不把公开医生创建为本系统医生账号，也不把公开资料中的医生接入现有工作量分配算法；
- 不让患者选择的预约医生改变 `case_assignments`、`cases.claimed_by`、工作量或再平衡状态；
- 不修改追问最多轮数、患者停止按钮、模型是否继续追问、Critical Agent 状态机、`round` 或 `maxRounds`；
- 不修改小程序问卷；小程序已有自己的多选逻辑，不在本网页改造范围内；
- 不运行时抓取好大夫网页，不展示第三方评分、问诊价格或平台服务状态；
- 不新增取消/改约状态机，也不预留未使用的复杂扩展层；
- 不新增 hash、contract freeze、baseline 或发布 gate。现有 Git、迁移、主键、事务、唯一约束、类型和测试足以覆盖本设计中的一致性风险；
- 不移除项目已有的认证、数据安全、不可逆操作和正式发布保护。

## 4. 现有架构与改造落点

### 4.1 医生端现状

`DoctorShell` 负责医生工作台外壳与 `/doctor`、`/doctor/cases/:caseId` 路由，并按病例状态选择正文：

- 待接诊或需复核：`IntakeCanvas`；
- 接诊中：`ConsultationWorkspace`；
- 已完成：`AssessmentPlan`。

现有详情接口已经提供分析结果、诊断候选、建议、医生记录、修订信息和权限状态。后端已经存储 `case_present_illness` 与 `clarification_exchanges`，但当前医生详情没有完整投影这两类数据。因此本次扩展现有详情 DTO 和装配逻辑，不新增第二套病例详情接口。

### 4.2 患者结果页现状

患者结果页已展示系统分析，并会尝试读取内部病例分配结果。内部分配是医生工作台的运行机制，不应成为患者预约信息。改造后，结果页停止展示内部 assignment 卡片，改为读取独立的预约选项与患者自己的预约记录。

### 4.3 追问现状

`PatientClarificationChat` 已经：

- 动态遍历模型返回的 `options`；
- 支持 `single`、`multi` 和 `free_text`；
- 允许每题 1–12 个选项；
- 当前把多选数组按患者点击顺序用 `、` 拼接成现有字符串答案；
- 保留语音转写和文本输入。

因此本次只统一交互呈现，不改变后端答案契约或持久化格式。

### 4.4 导诊现状

现有 Diagnosis Agent 和 KG-only 路径都会产生 `triage_departments`，但当前是自由文本列表；患者投影使用一份展示允许列表，内部派单又使用子串包含规则生成科室代码。这三处可以漂移，也无法证明不同主诉实际会得到不同科室。

本次将导诊视为我方端到端交付：约束 Diagnosis Agent/KG-only 只输出可识别的正式科室候选，再由后端共享 canonical resolver 产生唯一 `departmentCode`。前端只消费结果，不用主诉关键词另造医学分科逻辑。

## 5. 总体架构与责任边界

### 5.1 分工

| 内容 | 责任方 | 本次处理方式 |
|---|---|---|
| 不同主诉应导诊到哪个科室 | 我方 | 覆盖 Diagnosis 路由 Prompt、路由相关 KG 节点/边、canonical taxonomy/resolver、结果投影与真实多主诉验收 |
| 取消固定三轮、患者每轮主动停止、模型判断是否继续及何时结束 | 合作者 | 仅这三项行为及为实现它们必须改动的状态字段/判断属于对方；不包括问题呈现、结束状态消费、Diagnosis 导诊或其他模型/KG 能力 |
| 医生端电子病历正文 | 我方 | 设计、实现并验收 |
| 患者结果页、科室展示、医生目录与预约 | 我方 | 设计、实现并验收 |
| 有选项追问统一多选 | 我方 | 只改表示层与答案顺序，不改模型链路 |
| 多主诉真实环境导诊与预约联调 | 我方 | 从主诉、KG/模型、resolver、结果投影到预约页全链验收；对方只需保持上述三项动态追问行为的接口可合并 |

我方可以先用严格的固定 `departmentCode` fixture 完成消费合同、权限和页面测试，但这不能替代真实导诊测试。最终交付前必须使用目标 KG、索引和模型，从不同主诉实际跑到具体科室与医生目录。主诉到科室、科室到 code、code 到页面或页面到预约的任何错误都由我方定位和修正。

### 5.2 我方必须保证

我方的完整导诊与预约链必须满足以下不变量：

1. 患者端不根据主诉文本自行猜科室，也不把科室写死为小儿外科；
2. 预约目录只接受系统结果中的 canonical `departmentCode`，不能反向改变分析结果；
3. 医生卡片的 `departmentCode` 必须与病例结果完全一致，不允许为了“有医生可显示”自动回退到小儿外科或其他科室；
4. 后端 POST 再次校验医生、科室和时段，恶意客户端提交跨科医生时必须拒绝；
5. 权威 `urgency=emergency`、纵深防御命中 `departmentCode=emergency`、`departmentCode=null` 或无法映射的科室不展示普通号源，也不允许创建常规预约；
6. 已识别的 routine 科室没有配置目录或未来三天无号时显示稳定空状态，不能换成其他科室医生；
7. 预约医生与内部派单医生继续隔离，预约不能修改科室分析或内部派单；
8. 固定科室消费矩阵覆盖 22 个已配置正式科室、已识别但未配置目录的 routine 代码、`emergency`、`critical_care`、`null/未映射` 和多科室歧义；
9. 经评审的多主诉用例必须从真实输入开始产生预期 `departmentCode`，并至少专门证明两条明显不同的主诉不会被固定导向同一默认科室。

### 5.3 独立架构

本次采用“最小完整纵向切片”：复用现有病例、分析、认证和内部派单，在旁边增加一个独立、可持久化的患者预约能力。

```text
患者问诊与分析
    ├─ 系统结果 ───────────────→ 患者结果页
    │                              ├─ 建议科室与诊疗建议
    │                              └─ 三日推荐医生目录 + 患者预约
    │
    └─ 现有内部病例分配 ────────→ 医生工作台队列
                                      └─ 统一电子病历正文
```

两条医生关系相互独立：

- 患者预约关系：患者选择公开医生与时间，只对该患者可见；
- 内部病例分配关系：系统把病例交给已注册的内部医生账号，用于现有医生工作台。

因此患者预约医生 A 时，内部仍可把病例分配给系统账号医生 B。患者结果与预约页面只显示 A，不显示 B；内部工作台也不把 A 当成本系统账号。这个隔离是当前尚未接入医院医生账号和排班系统时的明确设计边界。未来接入医院系统后，再以医院医生主数据把两者映射为同一真实身份。

## 6. 医生端电子病历设计

### 6.1 视觉边界

采用已确认的第一版设计：

- 顶部蓝色导航、左侧匿名患者队列、右侧/底部操作按钮保持现有组件和视觉语言；
- 只把中间病例正文改成白底、细边框、明确标签列的电子病历表格；
- 标题使用“电子病历”，正文保持现代网页的留白、字号和蓝色强调色；
- 不复制参考图片中的老式工具栏、图标、标尺、灰褐色背景或周边按钮风格；
- 不显示参考图片中的“过敏史”“病历陈述者”“可靠程度”；
- 顶部患者信息改为姓名、年龄、性别和就诊状态。

### 6.2 统一病历骨架

等待接诊、接诊中、已完成三种状态均按以下顺序呈现：

1. 患者信息：姓名、年龄、性别、就诊状态；
2. 主诉；
3. 现病史；
4. 问诊记录；
5. 系统拟诊；
6. 建议诊疗项目；
7. 医生诊疗区，仅在相应状态出现；
8. 证据与推理来源继续放在既有抽屉中，不塞入病历正文。

“问诊记录”按轮次和原始时间顺序展示，每轮内部按问题顺序展示“问/答”。多选答案仍按服务端保存的患者原始表达显示，不拆成系统推断出的新症状。

当前累计 `presentIllness` 已经包含各轮补问的“问/答”原文，因此“现病史”和下方结构化“问诊记录”会有部分内容重复。首版明确接受这种重复：前者是进入分析的完整病历文本，后者是便于医生逐题核查的审计视图。实现不得用字符串截断或正则从现病史中删除补问文本，以免误删患者原始描述。

### 6.3 三种状态

#### 待接诊或需复核

- 病历正文只读；
- 显示患者信息、主诉、现病史、问诊记录、系统拟诊和建议诊疗项目；
- 保留现有“稍后处理”“接诊并记录”等操作；
- 没有医生结论时不显示空白的医生诊疗编辑表单。

#### 接诊中

- 上半部分仍是同一份只读病历；
- 下半部分承载现有医生记录、评估和计划编辑能力；
- 保留现有 650ms 自动保存、修订号、ETag、`If-Match`、幂等键、并发冲突提示和恢复逻辑，不重写这条写入链路；
- 系统拟诊区域始终标为“系统辅助结果，待医生确认”，不会被编辑框覆盖。

#### 已完成

- 先显示原始病历和系统辅助结果；
- 再显示医生最终结论、诊疗计划、备注及修订历史；
- “系统拟诊”和“医生最终结论”使用不同标题和视觉层级，禁止合并成一个看似统一确认的诊断；
- 继续使用现有修订入口，不另建第二套修订记录。

### 6.4 系统拟诊映射

前端建立纯展示映射器，从现有分析详情生成稳定的电子病历展示模型：

- `诊断候选` 第一项：首要拟诊；
- 其余 `诊断候选`：其他可能；
- `鉴别方向`：鉴别诊断方向；
- `推荐检查`：建议检查；
- `处置建议`：建议措施；
- `candidateDirections` 只在没有结构化 decision 时作为兼容回退；
- 同一条内容不能同时出现在结构化区域和回退区域；
- `导诊科室`、`推理路径`、review/critic 信息不得误归类为诊疗项目。

所有映射都只负责呈现，不能改写后端分析结论、补造诊断或把系统 review 文本变成医疗建议。

### 6.5 医生详情契约扩展

继续使用现有 `GET /api/v1/doctor/cases/{caseId}`，在严格响应 DTO 中补充：

```ts
type DoctorClarificationHistory = {
  round: number;
  promptAnswers: Array<{
    promptId: string;
    promptText: string;
    answerText: string | null;
  }>;
};

type DoctorCaseDetailExtension = {
  patientName: string | null;
  presentIllness: string;
  clarificationHistory: DoctorClarificationHistory[];
};
```

约束如下：

- `presentIllness` 没有内容时返回空字符串，前端显示“暂未记录”；
- `clarificationHistory` 没有记录时返回空数组，前端显示“暂未记录”；
- 轮次与问答按后端持久化顺序稳定返回；
- 每轮以原始 prompts 为顺序基准并按 `promptId` 连接 answers；合法但未提交答案的问题返回 `answerText=null`，前端明确显示“未回答”，不跳过问题；
- 字段结构不合法时由严格 DTO 拒绝响应，不让前端猜测半份临床内容；
- 左侧队列 DTO 继续匿名，不增加真实姓名。

后端 Pydantic 合同、前端 TypeScript 类型、响应字段允许列表、运行时校验器和详情 mapper 必须在同一改动中同步；否则现有严格前端合同会把多出或缺少字段的响应判为 `INVALID_RESPONSE`。

### 6.6 患者姓名权限

在医生端，真实姓名只允许出现在被授权病例的详情中：

- 请求者必须是已启用、已审核的正式医生账号；
- 请求者必须满足现有病例分配或病例访问权限；
- 旧 access code、未审核账号、已停用账号或无权病例只得到 `null` 或既有 404/403 行为；
- 前端在 `patientName=null` 时显示既有匿名患者标识；
- 响应不增加电话、证件号、出生日期、监护人联系方式、医生执业信息等额外隐私字段。

详情装配必须显式校验医生 profile 当前 `verification_status=approved`。患者姓名应在 `build_doctor_case` 的同一读取快照内，通过病例归属与患者 profile 读取允许字段；不能绕过医生权限去调用患者接口，也不能先返回详情再异步补姓名。

## 7. 患者结果与预约设计

### 7.1 页面结构

分析完成后的页面按以下顺序展示：

1. **结果摘要**：具体建议科室、就诊方向、可能方向、建议检查和建议措施；
2. **推荐预约医生名单**：按匹配度排列的医生卡片；首屏四位，必要时可展开全部；
3. **医生三日排班**：卡片内使用固定文案“未来三天排班”和上下箭头表达折叠状态；展开后按日期展示今天、明天和后天的可选时段或“暂无号源”；
4. **预约确认**：选中医生和时间后的确认操作；
5. **已预约摘要**：提交成功或刷新后显示患者已选医生、科室、日期和时间。

结果摘要与预约模块相互独立。预约接口失败时，系统分析仍然完整可见。

### 7.2 展示条件

以下条件决定服务端是否生成、返回并允许选择新的预约号源：

- 病例属于当前正式患者账号；
- 病例已经完成系统分析并可展示结果；
- 分析不处于 `needs_clinician_review=true` 的现有医生复核保护状态；
- 后端结果投影中的权威 `urgency` 不等于 `emergency`；
- 结果投影中存在明确、已识别的 canonical `departmentCode`。

结果页仍调用一次只读 options GET，用于跨刷新恢复已有预约；该读取不会创建状态。`urgency === "emergency"` 是急症判断的权威依据；`departmentCode === "emergency"` 只作为纵深防御，任一条件命中都不得生成医生号源或新建普通预约。急症且没有历史预约时，GET 返回不可预约，页面只显示既有紧急安全提示；已经存在预约时，GET 只返回历史预约快照和空 `doctors`，安全提示仍占主导。`needs_clinician_review=true` 时继续保留现有医生复核提示，没有历史预约时不返回新号源、不开放新预约。无法映射到明确科室时，结果照常显示，但没有历史预约时不出现空的医生模块。已识别的 routine 科室即使暂未配置医生目录，也可以得到空 `doctors`，页面显示“未来三天暂无可选择的医生号源”，不能跨科回退。

### 7.3 科室标识

患者结果保留现有 `department: string | null` 展示字段，只新增规范化 `departmentCode: string | null`，不做破坏性重命名。预约 options 可以独立使用嵌套的 `department.code/name`。后端内部只有一个解析结果：

```ts
type ResolvedDepartment = {
  code: string | null;
  name: string | null;
  status: "single" | "ambiguous" | "unmapped" | "emergency";
};
```

Diagnosis Agent 的路由 Prompt 属于本次范围：在证据足够时，`triage_departments` 只输出一个允许列表中的正式科室名；证据不足时输出空列表，不用默认小儿外科补位。KG-only 路径中的 `TriageDepartment` 节点和 `TRIAGE_TO` 边也必须使用同一 taxonomy。为兼容历史分析或异常模型输出，resolver 仍接受列表，但不同 routine code 同时出现时会标记为 `ambiguous`，不猜主科室。

首版把能够明确识别的科室别名整理成一个后端共享的 canonical department resolver，患者结果、内部派单和预约都消费这一份 `ResolvedDepartment`。内部派单仍保留自己的医生账号科室支持范围和既有兜底，但删除现有子串包含式科室判断；浏览器不解析中文：

```text
系统分析中的科室名称/已知别名
    → 后端允许列表映射
    → departmentCode + department
```

首版显式映射分成“已配置目录”和“已识别但暂无目录”两类：

| canonical code | 精确别名 | 患者显示名 | 首版目录 |
|---|---|---|---|
| `pediatric_surgery` | 小儿外科、儿外科 | 小儿外科 | 有 |
| `pediatrics` | 小儿科、儿科 | 小儿科 | 有 |
| `child_health` | 儿童保健科 | 儿童保健科 | 有 |
| `neonatology` | 新生儿科 | 新生儿科 | 有 |
| `gynecology` | 妇科 | 妇科 | 有 |
| `obstetrics` | 产科 | 产科 | 有 |
| `reproductive_medicine` | 生殖中心、生殖医学中心 | 生殖中心 | 有 |
| `genetic_counseling` | 遗传与优生门诊、遗传咨询科 | 遗传与优生门诊 | 有 |
| `thyroid_breast_surgery` | 甲状腺、乳腺外科、甲状腺乳腺外科 | 甲状腺、乳腺外科 | 有 |
| `plastic_surgery` | 整形外科、整形科 | 整形外科 | 有 |
| `prenatal_diagnosis` | 产前诊断中心、产前诊断科 | 产前诊断中心 | 有 |
| `pediatric_nephrology` | 儿童肾脏病中心、儿童肾脏科、小儿肾脏科 | 儿童肾脏病中心 | 有 |
| `pediatric_ent` | 小儿耳鼻喉科、儿童耳鼻喉科 | 小儿耳鼻喉科 | 有 |
| `pediatric_cardiac_surgery` | 儿童心外科、小儿心外科、儿童心脏外科 | 儿童心外科 | 有 |
| `pediatric_thoracic_surgery` | 儿童胸外科、小儿胸外科 | 儿童胸外科 | 有 |
| `pediatric_orthopedics` | 小儿骨科、儿童骨科 | 小儿骨科 | 有 |
| `urology` | 泌尿外科、小儿泌尿外科 | 泌尿外科 | 有 |
| `andrology` | 男科、生殖男科 | 男科 | 有 |
| `ophthalmology` | 眼科、小儿眼科、儿童眼科 | 眼科 | 有 |
| `stomatology` | 口腔综合科、口腔科 | 口腔综合科 | 有 |
| `traditional_chinese_medicine` | 中医科、中医学 | 中医科 | 有 |
| `acupuncture` | 针灸科、针灸门诊 | 针灸科 | 有 |
| `gastroenterology` | 消化内科、消化科、消化专科 | 消化内科 | 无 |
| `general_surgery` | 普通外科、普外科 | 普通外科 | 无 |
| `gastrointestinal_surgery` | 胃肠外科 | 胃肠外科 | 无 |
| `hepatobiliary_surgery` | 肝胆外科 | 肝胆外科 | 无 |
| `colorectal_surgery` | 肛肠外科、结直肠外科 | 肛肠外科 | 无 |
| `emergency` | 急诊、急诊科 | 急诊科 | 禁止普通预约 |
| `critical_care` | 重症医学科、重症监护科、PICU | 重症医学科 | 禁止普通预约 |

别名只允许 trim、标点统一和完整值查表；一个别名只能属于一个 code。不得用子串匹配，不得把“胃肠”自动解释为某个科室，也不得根据年龄把“消化内科”改成“小儿科”。`gastroenterology` 在获得同院正式消化科医生名单前保持空目录，绝不能拿儿科医生补位。

权威 `urgency=emergency` 时必须强制输出 `departmentCode=emergency`。在权威 urgency 尚未命中时，分析中的完整值“急诊/急诊科”也可以精确映射为 `emergency`；只要任一路径命中 emergency，就优先于所有 routine code，不进入普通多科室歧义判断，也不生成普通号源。

患者结果无法通过显式别名精确映射时返回 `departmentCode=null`。在没有 emergency 的前提下，同一分析若命中两个或以上不同 routine code，首版也返回 `departmentCode=null` 并视为歧义，不按列表顺序猜主科室；同一个 code 的多个合法别名不算歧义。既有 `department` 展示字段仍可保留患者安全文本，但不会因此开放预约。`needs_clinician_review=true` 时 resolver 可为内部定位保留规范结果，但患者投影和预约 API 必须继续执行现有复核保护，不因本次改造提前开放普通号源；emergency 始终优先。

内部派单先使用共享 resolver；没有匹配内部医生时可以继续应用既有 `general_medicine` 兜底，但该兜底绝不能回流为患者可见科室或号源。新增或修改预约科室必须进入共享显式别名表，不能另建一份可能漂移的患者端映射。这 22 个预约 code 也不自动扩展内部医生注册科室；公开预约目录与内部医生账号继续隔离。

### 7.4 公开医生目录

首版使用后端代码中的只读目录，例如 `appointment_catalog.py`。目录数据人工整理自公开来源，运行时不访问第三方站点。

```ts
type AppointmentDoctorCatalogEntry = {
  doctorCode: string;
  displayName: string;
  title: string;
  departmentCode: string;
  departmentName: string;
  sourceDepartmentName: string;
  specialties: string[];
  focusTags: string[];
  bio: string;
  sourceUrl: string;
  weeklySlotRules: Array<{
    weekday: 1 | 2 | 3 | 4 | 5 | 6 | 7;
    localStartTimes: string[];
    durationMinutes: number;
  }>;
};
```

`weekday` 采用 ISO 8601：`1` 表示周一，`7` 表示周日；服务端统一在 `Asia/Shanghai` 时区解释，不能直接套用 JavaScript `Date.getDay()` 的 `0–6` 编号。

初始 `pediatric_surgery` 目录来自[小儿外科公开医生列表](https://www.haodf.com/hospital/686/keshi/14253/tuijian.html?type=keshi)：

| 医生 | 职称 | 用于匹配的公开擅长摘要 |
|---|---|---|
| 刘明坤 | 副主任医师 | 小儿普外、肝胆与肝肠疾病、新生儿外科、微创及围手术期营养 |
| 林宇 | 副主任医师 | 小儿胃肠外科、新生儿外科、胎儿外科、先天性胃肠道疾病 |
| 黄文华 | 主治医师 | 阑尾炎、肠套叠、肠梗阻、先天性巨结肠及常见小儿外科疾病 |
| 沈勇 | 主治医师 | 常见小儿外科、腹痛、便秘、便血、腹泻及先天性消化道疾病 |

`pediatrics` 目录来自[小儿科公开医生列表](https://www.haodf.com/hospital/686/keshi/14248/tuijian.html?type=keshi)，四位医生覆盖不同儿科方向，消化、呼吸和肾脏只作为组内匹配标签：

| 医生 | 职称 | 用于匹配的公开擅长摘要 |
|---|---|---|
| 叶红 | 副主任医师 | 小儿消化系统疾病、胃炎、腹泻 |
| 林海 | 主任医师 | 儿童危重病识别、心血管及儿科疑难病，包括迁延性腹泻与营养不良 |
| 王世彪 | 主任医师、副教授 | 小儿呼吸道疾病、肺炎与哮喘 |
| 钱亨强 | 主任医师、副教授 | 小儿肾脏、泌尿系统感染、浮肿与遗尿 |

`child_health` 目录来自[儿童保健科公开医生列表](https://www.haodf.com/hospital/686/keshi/13436/tuijian.html?type=keshi)，只用于模型明确给出的儿童保健、营养、喂养或生长发育方向，不能承接急腹症：

| 医生 | 职称 | 用于匹配的公开擅长摘要 |
|---|---|---|
| 刘秀梅 | 副主任医师、副教授 | 儿童营养性疾病、体格发育、喂养困难及发育行为问题 |
| 陈曦 | 主任医师 | 营养喂养、营养不良、肥胖与生长发育 |
| 肖子如 | 副主任医师 | 婴幼儿营养性疾病、生长发育异常筛查及儿科常见病 |
| 连大华 | 副主任医师 | 儿童保健、儿童营养及营养性疑难病症 |

`neonatology` 目录来自[新生儿科公开页面](https://www.haodf.com/hospital/686/keshi/13434.html)，只有模型明确给出新生儿科时才显示，前端和预约服务不得仅凭年龄自行改科：

| 医生 | 职称 | 用于匹配的公开擅长摘要 |
|---|---|---|
| 徐颖 | 副主任医师 | 新生儿黄疸、牛奶蛋白过敏、胃食管反流、腹泻、肠炎、血便及营养保健 |
| 王建云 | 主任医师 | 儿科常见病、新生儿黄疸、感染及新生儿脑病 |
| 陈涵强 | 主任医师、教授 | 新生儿复杂疑难病、危重症、感染和呼吸衰竭 |
| 杨长仪 | 主任医师、副教授 | 新生儿呼吸衰竭、早产儿与低出生体重儿并发症、感染 |

`gynecology` 目录来自[妇科公开医生列表](https://www.haodf.com/hospital/686/keshi/13713/tuijian.html?type=keshi)，只有我方 canonical 导诊结果明确给出妇科时才显示，不能作为女性腹痛的默认兜底：

| 医生 | 职称 | 用于匹配的公开擅长摘要 |
|---|---|---|
| 姚宝钗 | 主任医师、教授 | 子宫内膜异位症、子宫肌瘤、卵巢肿瘤及不孕症 |
| 谢熙 | 主任医师 | 妇科微创、良性肿瘤、子宫内膜异位症及不孕不育 |
| 张白雪 | 主任医师 | 妇科常见病、疑难病及难治性子宫内膜异位症 |
| 郑祥钦 | 主任医师 | 妇科肿瘤、子宫内膜异位症、生殖道出血、炎症及盆底疾病 |

新增五组同样仅使用福建省妇幼保健院公开名单：

| 科室 | 医生与职称 | 公开擅长摘要 |
|---|---|---|
| 产科 | 卢芳（主任医师） | 正常产科、高危产科 |
| 产科 | 刘兆董（副主任医师） | 围产保健、妊娠期高血压、双胎妊娠及危急重症 |
| 产科 | 刘青闽（主任医师） | 高危妊娠、胎心监护及妊娠高血压 |
| 产科 | 陈水仙（主任医师） | 围产保健、优生优育、高危妊娠及妊娠并发症 |
| 生殖中心 | 郑备红（主任医师、副教授） | 生殖内分泌、女性不孕及辅助生殖技术 |
| 生殖中心 | 徐慧灵（副主任医师） | 不孕症、多囊卵巢综合征、人工授精及试管婴儿 |
| 生殖中心 | 廖秀花（副主任医师） | 不孕症、输卵管堵塞、生殖内分泌及卵巢早衰 |
| 生殖中心 | 姜雯雯（主治医师） | 不孕不育评估 |
| 遗传与优生门诊 | 何淑琼（副主任医师） | 复发性流产、生殖免疫、产前诊断与遗传咨询 |
| 遗传与优生门诊 | 林娜（主任医师、副教授） | 不良孕产史、遗传优生与产前诊断 |
| 遗传与优生门诊 | 何德钦（副主任医师） | 遗传、优生优育咨询、产前诊断与习惯性流产 |
| 遗传与优生门诊 | 李丽英（副主任医师） | 遗传与优生咨询、高危产科 |
| 甲状腺、乳腺外科 | 黄晓曦（主任医师、副教授） | 乳腺良恶性疾病、乳腺微创与甲状腺疾病 |
| 甲状腺、乳腺外科 | 刘瑞磊（副主任医师、副教授） | 乳腺结节、乳腺炎、乳腺疾病及甲状腺疾病 |
| 甲状腺、乳腺外科 | 陈壮威（副主任医师） | 乳腺与甲状腺外科疾病 |
| 整形外科 | 陈敏建（副主任医师） | 血管瘤、体表肿物、唇腭裂、耳畸形、疤痕及女性/儿童整形 |
| 整形外科 | 陈平（副主任医师） | 女性与儿童整形外科常见问题 |

最终预约目录覆盖 22 个同院正式普通临床科室，共 57 位可核验的公开医生。除上表十组外，还包含产前诊断中心、儿童肾脏病中心、小儿耳鼻喉科、儿童心外科、儿童胸外科、小儿骨科、泌尿外科、男科、眼科、口腔综合科、中医科和针灸科。公开名单少于四人的科室按实际数量展示，不用 A/B/C/D 虚构人员补齐。`gastroenterology`、`general_surgery`、`gastrointestinal_surgery`、`hepatobiliary_surgery`、`colorectal_surgery` 等已识别 routine code 在没有同院正式目录时返回稳定空状态，不跨科回退也不引入其他医院。`emergency` 和 `critical_care` 永不进入普通预约；内部 `general_medicine` fallback 不成为患者目录。

医生卡片展示 2–3 个与当前病例最相关的擅长标签，完整 `bio` 可截断展示。公开资料中的评分、票数、平台问诊价格和“是否开通预约”不进入本系统目录。

排班是目录中的展示性配置，通过一周内的轮换确保每个已配置路由组每天至少有医生可选。服务端返回从上海本地“今天”起连续三个自然日内仍未过去且未被预约的时间，不解释排班数据性质。

医生未来三天均没有剩余时段时不展示该医生卡片；只要三天内任一日期有号就可参与排序。卡片默认不展开排班，点击后始终列出三个日期，没有号的日期显示“暂无号源”。若全部医生未来三天均无号，预约区域显示“未来三天暂无可选择的医生号源”；已有预约仍优先显示其持久化摘要。

### 7.5 医生匹配

首版采用确定性匹配，不引入另一个模型：

1. 只保留公开正式科室 `departmentCode` 与建议科室代码完全一致的医生组；目录中的 `departmentName` 与 `sourceDepartmentName` 均按公开正式科室记录，不能用擅长方向伪造科室；
2. `visitDirection` 固定取现有 `possibleDirections` 中第一个非空患者安全文本，没有则为 `null`；全部 `possibleDirections` 共同参与匹配，现有通用 `action` 不参与医学标签匹配；
3. 使用显式、可测试的标签别名表把方向文本规范为 `focusTags`，只允许去空白、统一标点和已列出的完整别名映射，例如“急性阑尾炎（待排除）”映射为“阑尾炎”，不做任意子串猜测；
4. 规范标签与医生 `focusTags` 重叠越多，医生越靠前；
5. 分数相同时按目录中的稳定顺序排序；
6. 有重叠时生成基于命中标签的简短理由，例如“擅长小儿胃肠外科及阑尾炎相关诊疗”；
7. 零重叠不隐藏同一正式科室目录中的医生，仍按稳定目录顺序展示其 2–3 个普通擅长标签，理由使用固定模板“可接诊{departmentName}常见疾病”；
8. 不显示虚构的匹配百分比。

首版不启用 `relatedDepartmentCodes` 或自动跨科扩展。新增科室只能显式增加 canonical code、公开医生目录、来源链接和合同测试；病例结果未命中该代码时，该组医生不可见。

### 7.6 时间规则

- 服务端以 `Asia/Shanghai` 计算从“今天”起连续三个自然日及目录中的本地排班；
- 数据库存储 UTC 的 `starts_at` 与 `ends_at`；
- API 返回带时区的 ISO 8601 时间及明确的 `timezone`；
- 浏览器不得用自己的系统时区判断号源是否过期；
- 服务端过滤已过去的时间和已占用时间；
- 提交时再次校验，不能信任先前 GET 的旧页面状态。
- 周日到周一的切换、UTC 与上海本地日期换算必须以服务端本地日期为准，避免把周日规则错套为周一规则。

## 8. 预约数据设计

### 8.1 新表

数据库由 schema V5 普通迁移到 V6，新增 `patient_appointments`：

| 字段 | 约束 | 用途 |
|---|---|---|
| `id` | 主键 | 预约记录标识 |
| `case_id` | `UNIQUE`、`REFERENCES cases(id) ON DELETE CASCADE` | 每个病例最多一个预约；删除病例时一起清理 |
| `patient_account_id` | `REFERENCES accounts(id) ON DELETE RESTRICT` | 固定预约所属患者；有预约时禁止删除账号 |
| `doctor_code` | 非空 | 公开目录稳定代码 |
| `doctor_name_snapshot` | 非空 | 防止目录改名影响历史显示 |
| `department_code` | 非空 | 预约时的规范科室代码 |
| `department_name_snapshot` | 非空 | 预约时科室显示快照 |
| `starts_at` | 非空 UTC | 开始时间 |
| `ends_at` | 非空 UTC | 结束时间 |
| `created_at` | 非空 UTC | 创建时间 |

另设 `UNIQUE(doctor_code, starts_at)`，保证同一医生同一时段只能被一个病例预约。

预约成功沿用现有审计表写入：`actor=patient_account_id`、`action=appointment_created`、`resource_type=patient_appointment`、`resource_id=appointment.id`、`revision=0`，并使用 UUID 格式的预约主键满足现有审计约束。审计与预约插入处在同一事务中。

首版不增加 slots 表、预约状态、取消时间、支付字段或外部医院流水号。号源由目录规则即时生成，占用情况由 `patient_appointments` 查询。Git 管理医生目录修改，普通迁移和数据库约束管理持久化结构，不增加额外 hash 或版本冻结机制。

### 8.2 与内部派单隔离

创建预约不得写入或触发：

- `case_assignments`；
- `cases.claimed_by`；
- `last_assigned_at`；
- 医生容量、负载、轮转或再平衡；
- 内部医生账号资料。

现有内部派单继续运行，使测试医生工作台能收到病例。患者结果页不得请求或展示内部 assignment 信息；为兼容其他现有调用保留 assignment API，不把它误写成预约数据源。

## 9. 预约 API

### 9.1 获取选项

```http
GET /api/v1/patient/cases/{caseId}/appointment-options
```

GET 与 POST 共用一个严格预约视图：

```ts
type AppointmentView = {
  id: string;
  caseId: string;
  doctorCode: string;
  doctorName: string;
  departmentCode: string;
  departmentName: string;
  startsAt: string;
  endsAt: string;
  createdAt: string;
  timezone: "Asia/Shanghai";
};

type AppointmentOptionsView = {
  caseId: string;
  date: string;
  timezone: "Asia/Shanghai";
  department: { code: string; name: string };
  visitDirection: string | null;
  doctors: Array<{
    doctorCode: string;
    displayName: string;
    title: string;
    departmentName: string;
    bio: string;
    specialtyTags: string[];
    matchReason: string;
    sourceUrl: string;
    slots: Array<{
      startsAt: string;
      endsAt: string;
      displayTime: string;
    }>;
  }>;
  appointment: AppointmentView | null;
};
```

这个持久化视图不包含医生职称和来源链接；职称、擅长与 `sourceUrl` 只属于当次公开目录卡片。`startsAt`、`endsAt`、`createdAt` 仍是带时区的 ISO 8601 时间，`timezone` 明确患者显示时使用 `Asia/Shanghai`。这样即使目录以后调整，历史预约仍能用数据库快照稳定显示姓名、科室和时间。

响应示意：

```json
{
  "caseId": "case-id",
  "date": "2026-08-24",
  "timezone": "Asia/Shanghai",
  "department": {
    "code": "pediatric_surgery",
    "name": "小儿外科"
  },
  "visitDirection": "急性阑尾炎（待排除）",
  "doctors": [
    {
      "doctorCode": "fjfy-pedsurg-huang-wenhua",
      "displayName": "黄文华",
      "title": "主治医师",
      "departmentName": "小儿外科",
      "bio": "擅长小儿外科常见病及胃肠外科相关疾病的诊治。",
      "specialtyTags": ["阑尾炎", "肠套叠", "肠梗阻"],
      "matchReason": "擅长小儿急腹症及常见胃肠外科疾病",
      "sourceUrl": "https://www.haodf.com/hospital/686/keshi/14253/tuijian.html?type=keshi",
      "slots": [
        {
          "startsAt": "2026-08-24T06:00:00Z",
          "endsAt": "2026-08-24T06:20:00Z",
          "displayTime": "14:00"
        }
      ]
    }
  ],
  "appointment": null
}
```

GET 的处理顺序固定为：先校验认证与病例归属，再读取已有预约，最后才判断能否创建新预约。若病例已有预约，始终返回 `200`、持久化 `appointment` 快照和空 `doctors`；外层 `date`、`timezone` 与 `department` 从预约快照构造，其中 `date` 由 `startsAt` 按 `Asia/Shanghai` 换算，`visitDirection` 可以取当前安全文本或 `null`。这样即使当前 `departmentCode=null`，响应仍满足严格 `AppointmentOptionsView`。前端直接显示预约摘要并不再允许重新选择。即使分析结果后来变为急症、空科室或不可预约，已有记录仍作为历史事实恢复，但当前急症安全提示必须保持主导，不能把预约摘要表达成可以等待就诊的依据。

只有病例没有已有预约时才应用可预约性门禁。拥有正式患者账号但病例尚未分析完成、`needs_clinician_review=true`、权威 `urgency=emergency`、纵深防御命中 `departmentCode=emergency`，或 `departmentCode=null/未映射` 时，GET 固定返回 `409 APPOINTMENT_NOT_AVAILABLE`；无权病例仍返回 404。已识别的 routine 科室在没有目录、未来三天没有剩余号源或号源已满时都返回 `200`、空 `doctors` 和空状态所需的日期/科室信息。

### 9.2 创建预约

```http
POST /api/v1/patient/cases/{caseId}/appointment
Content-Type: application/json
Idempotency-Key: <existing-client-generated-key>

{
  "doctorCode": "fjfy-pedsurg-huang-wenhua",
  "startsAt": "2026-08-24T06:00:00Z"
}
```

客户端只能提交医生代码和开始时间。服务端从目录与病例结果派生医生姓名、科室、结束时间和显示快照，不能接受客户端上传这些可信字段。

GET 使用现有患者只读认证依赖；GET 与 POST 都额外要求 `principal.account_id` 存在，legacy case scope 不能预约。POST 使用现有 `_patient_session_mutation` 依赖，以获得正式患者会话、Cookie/CSRF 或小程序 bearer 校验，但不错误依赖分析 worker 健康状态。

事务内按以下顺序处理：

1. 校验正式患者账号和病例归属；
2. 如果该病例已有相同医生和时间的预约，返回现有预约；
3. 如果该病例已有不同预约，返回 `APPOINTMENT_ALREADY_CONFIRMED`；
4. 仅在没有已有预约时，校验病例分析已完成、`needs_clinician_review=false`、权威 `urgency` 非急症、`departmentCode` 也未命中急症防御且存在可映射 routine 科室；
5. 校验医生的正式科室代码与该科室完全一致，并存在于当前目录；
6. 校验提交时间是该医生未来三天内实际生成的时段，且尚未过去；
7. 插入预约并写入既有非临床审计事件；
8. 唯一时段冲突转换为 `APPOINTMENT_SLOT_UNAVAILABLE`；
9. 事务提交后返回严格 `AppointmentView`。

首次创建返回 `201 AppointmentView`；使用相同幂等键的重放返回既有幂等记录保存的同一 `201` 语义。病例已有相同医生和时间、但使用新幂等键时返回 `200 AppointmentView`；即使病例随后变为急症或不可映射，这一相同意图仍只恢复既有事实而不创建新记录。不同预约意图返回 `409 APPOINTMENT_ALREADY_CONFIRMED`，首版不提供改约。

并发插入失败后按冲突约束重新读取事实：命中 `UNIQUE(doctor_code, starts_at)` 返回时段不可用；命中 `UNIQUE(case_id)` 时，相同意图返回胜出的现有预约，不同意图返回已确认。不能依赖数据库异常字符串决定患者可见文案。

幂等处理复用项目已有 `idempotency_records` 和 service 模式，包括已有的请求载荷校验；本次不再增加另一套 hash 或幂等表。`APPOINTMENT_NOT_AVAILABLE`、`APPOINTMENT_ALREADY_CONFIRMED` 和 `APPOINTMENT_SLOT_UNAVAILABLE` 加入既有固定 problem 映射，不能把数据库异常文本直接返回给客户端。

### 9.3 错误恢复

- 获取选项失败：保留系统结果，预约区显示可重试状态；
- 创建时段冲突：提示该时段已被预约并刷新选项；
- 未来三天没有剩余时段：显示稳定空状态，不影响结果摘要；
- POST 超时或网络中断：先重新 GET 恢复服务端状态，再决定是否重试；
- 刷新、换设备或重新登录：从服务端读取预约，不使用 `localStorage` 作为事实来源；
- 无权病例：沿用现有跨患者 404 行为，避免泄漏病例存在性；
- 无已有预约时，急症或科室不支持：后端拒绝创建，即使恶意客户端直接调用 POST；已有预约只允许读取或相同意图恢复，不能新增或改约。

## 10. 追问选项多选设计

### 10.1 精确范围

本实施包只修改选项题的前端交互：

- `options.length > 0`：统一呈现复选框；
- `options.length === 0`：继续使用自由文本和现有语音入口；
- 不再依据模型的 `expects === "single"` 显示 radio；
- 不改变模型返回的 1–12 个选项上限；
- 请求 DTO 与字符串持久化格式不变；多选答案改为按模型原始选项顺序用 `、` 拼接；
- 不修改任何追问轮数、停止或模型判断逻辑。

所有选项题的本地 draft 值统一为 `string[]`。切换辅助函数先应用普通/排他选择规则，再用当前 `prompt.options` 过滤并排序选中值；`buildAnswers` 提交前再次以 `prompt.options` 为权威顺序归一化，然后拼成现有字符串。自由文本 draft 仍为 `string`。

该小改动应在对方的“取消三轮上限/主动停止/动态结束”差异合并稳定后落地，避免同时修改 `PatientClarificationChat` 重叠行。我们的差异集中在选项呈现、选择切换辅助函数和对应测试；追问题内容、页面导航和后续分析不因此移出我方范围。

### 10.2 排他选项

以下**完整标签**视为排他选项：

```text
以上均无、均无、都没有、不知道、不清楚、不确定、未知、记不清、无法回答
```

规则：

- 选择任一排他选项时清空普通选项；
- 选择普通选项时清空所有排他选项；
- 多个排他选项之间互斥；
- 提交时至少存在一个选择；
- 只做精确标签匹配，不能用“包含无字”等模糊判断，避免把“无力”等真实症状误判为排他项；
- 首版不扩展后端 `exclusiveOptions` 契约。

### 10.3 保持不变的行为

- 多选值顺序按选项原始顺序稳定输出；
- 文本题输入、语音转写、错误提示和发送状态保持原样；
- `round`、`maxRounds`、最多追问限制以及模型何时输出结束状态由合作者负责；我方前端负责消费该状态并正确跳转结果页；
- 我方只不改动“是否继续追问/何时结束”的决策；对方输出结束状态后，问题呈现、结果页跳转和分析仍由我方负责。

## 11. 安全与隐私

### 11.1 认证与授权

- 患者预约 GET/POST 必须使用现有正式患者认证；
- Web 继续使用 HttpOnly 会话与现有 CSRF 保护；
- 若相同 API 被小程序复用，继续使用既有 bearer 鉴权模式；
- GET 与 POST 都拒绝没有正式 `account_id` 的 legacy patient principal；
- POST 使用 session mutation 安全依赖，不绑定分析 worker readiness；
- 服务端校验病例归属，不能依赖页面路由或前端隐藏按钮；
- 医生真实姓名只在正式、有效、有权的医生详情请求中返回；
- 公开医生 DTO 只包含公开目录字段。

### 11.2 明确禁止泄漏的字段

患者可见预约响应不得包含：

- 本系统医生用户名、手机号、执业认证材料或账号审核状态；
- 内部医生容量、当前负载、分配记录或 `claimed_by`；
- 其他患者的预约、病例或时段占用来源；
- 第三方平台评分、价格或内部抓取元数据。

医生队列继续匿名。真实姓名只存在于经过授权的单病例详情中。

### 11.3 并发与不可逆操作

双击或并发预约的具体失败场景是两个患者同时提交同一医生同一时间。这里普通数据库事务与 `UNIQUE(doctor_code, starts_at)` 可以原子地保证只成功一次，现有幂等机制可以处理同一客户端重放，因此不需要新增 hash、contract freeze、baseline 或 gate。

预约首版没有删除操作；正式发布仍遵循项目已有发布流程。数据库迁移必须保留现有 0600 文件权限、外键、WAL 和备份/恢复要求。

## 12. 兼容与迁移

- schema V5→V6 是普通向前迁移，只新增表和索引，不重写现有病例、账号或派单数据；
- 迁移同时更新现有严格 schema contract、期望 metadata、迁移阶梯、必需表/索引清单和版本一致性校验；
- 旧分析无法被 canonical resolver 映射时投影为 `departmentCode=null`，仍能查看分析结果；没有已有预约时不展示预约模块，已有预约时只恢复持久化预约摘要；
- 医生详情新增字段提供安全空值，旧病例显示“暂未记录”；
- 现有 assignment API 可以为其他兼容场景保留，但患者结果页不再调用或展示它；
- 现有系统分析、医生完成、修订、自动保存和证据抽屉契约保持兼容；
- 医生目录是代码内只读数据，修改目录走普通代码审阅和测试；
- 多选仍提交现有字符串答案，后端存储和合作者的追问状态机不需要为此迁移。

迁移失败必须整体回滚，不能留下半张预约表或改变 schema 版本。应用启动时继续使用现有 schema 版本校验。

## 13. 测试设计

### 13.1 后端测试

导诊生产与统一解析：

- Diagnosis 路由 Prompt 要求证据足够时只选一个允许的正式科室，证据不足时不输出默认科室；
- agents 和 KG-only 路径对同一 taxonomy 输出相同 canonical code，路由相关 KG 只接受有效 `TriageDepartment`/`TRIAGE_TO` 绑定；
- 患者投影、内部派单与预约共用同一 `ResolvedDepartment`，不再存在首个命中与子串优先级两套结果；
- `needs_clinician_review=true` 时 resolver 可为内部定位保留规范结果，但患者投影与预约继续执行现有复核保护，不提前开放新号源；
- 经评审的合成多主诉生产矩阵覆盖 22 个已配置科室、无目录 routine、emergency、critical care 和 unmapped，并有专门的“不得恒定小儿外科”回归测试；`ambiguous` 只由历史/异常多科输出 fixture 验证 resolver 兼容行为，不作为新 Diagnosis 的正常预期输出。

数据库与预约：

- V5→V6 迁移保留全部既有数据、外键、索引、WAL 和 0600 权限；
- 迁移测试断言 `case_id ON DELETE CASCADE`、`patient_account_id ON DELETE RESTRICT` 及两个唯一约束；
- 同一病例最多一个预约；
- 两个患者并发抢同一时段时只有一个成功；
- 同一病例并发提交两个不同时段时只保留一个，并把另一个稳定映射为已确认；
- 插入中途失败会整体回滚；
- 相同幂等意图返回同一预约；
- 已预约病例提交不同医生或时间返回 `APPOINTMENT_ALREADY_CONFIRMED`；
- 已有预约后分析结果变为急症、空科室或不可映射时，GET 仍恢复快照且不返回新号源；相同意图 POST 恢复既有预约，不同意图仍拒绝；
- `needs_clinician_review=true` 且没有历史预约时保留现有复核保护，options GET/POST 均不开放新号源；已有预约时只恢复历史快照；
- 已占时段返回 `APPOINTMENT_SLOT_UNAVAILABLE`；
- 对没有已有预约且未完成分析、`needs_clinician_review=true`、权威 `urgency=emergency`、`departmentCode=emergency` 或 `departmentCode=null/无法映射` 的病例直接请求 options GET，稳定返回 `APPOINTMENT_NOT_AVAILABLE`；
- `urgency=emergency` 即使携带 routine `departmentCode` 也不能请求或创建普通预约；非急症但 `departmentCode=emergency` 同样被纵深防御拒绝；
- ISO weekday 按 `1=周一`、`7=周日` 解释，覆盖上海时区周日到周一边界及 UTC/本地日期跨日换算；
- 22 个已配置正式科室分别只返回自己的公开医生，医生数按可核验名单变化，任意跨科 `doctorCode` 都拒绝；
- 已识别无目录科室返回 200 和空 `doctors`，多科室歧义返回不可预约，内部 `general_medicine` fallback 不得出现在患者响应；
- canonical alias 使用表驱动测试覆盖全部完整别名、同 code 多别名、允许的空白/标点归一化和相似但未登记的 near-miss；
- 恶意医生代码、跨科医生、过去时间、非目录时段和急症病例全部拒绝；
- 预约创建不改变 assignment、`claimed_by`、负载或再平衡字段。
- assignment 兼容 API 可继续工作，但患者结果页不再调用它。
- 成功预约写入约定的 `patient_appointment` 审计记录，预约事务回滚时审计也回滚；

权限与 DTO：

- 患者只能读取和预约自己的病例；
- 跨患者访问不泄漏病例是否存在；
- Web CSRF 与 bearer 路径分别受保护；
- 公开医生 DTO 不包含账号、手机号、认证、容量和内部派单字段；
- 正式有权医生能看到姓名，无权、旧 access code 或未审核账号不能看到；
- 医生详情正确返回现病史和按轮次排序的问答历史；
- 非法详情结构严格失败，不输出猜测的临床内容。

### 13.2 前端测试

医生端：

- 三种病例状态均呈现同一病历章节顺序；
- 顶部、左侧队列和既有按钮组件/关键 class 保持不变；
- 患者信息只显示姓名、年龄、性别、状态；
- 不出现过敏史、病历陈述者、可靠程度；
- 诊断候选、鉴别方向、推荐检查和处置建议映射到正确区域；
- 回退数据不与结构化 decision 重复；
- 空现病史、空问答和空系统拟诊有稳定空状态；
- 接诊中自动保存、ETag 冲突和已完成修订测试继续通过。

患者端：

- 结果摘要先于预约模块；
- 已配置目录且未来三天有剩余号源的明确科室能显示医生卡片、擅长标签和匹配理由；首屏最多四位，超过四位可展开全部；
- 点击医生后完整列出未来三个日期，有号日期显示时段，无号日期显示“暂无号源”；
- `department` 旧展示字段保持兼容，新增 `departmentCode` 使用现有小写 canonical code；
- `visitDirection` 取第一个患者安全方向，显式标签别名可命中，零重叠时仍稳定显示同一正式科室医生；
- 急症的 options GET 只用于恢复已有预约；没有已有预约时返回不可预约，任何情况下都不返回普通医生号源；
- 没有已有预约且无科室代码时不显示空预约模块；已有预约时只恢复预约摘要，不返回医生号源；
- 未来三天无剩余号源时显示“未来三天暂无可选择的医生号源”；
- 上海时区下周日到周一边界与 UTC 日期换算正确命中对应 ISO weekday 排班；
- 选择、确认、成功、刷新恢复和登录恢复行为正确；
- 冲突后刷新号源，POST 超时后先 GET 恢复；
- 页面不展示“Demo”“演示”“模拟”“非医院真实号源”“真实挂号”等说明文字；
- 患者端不显示内部 assignment 医生。

追问：

- 旧 `single` prompt 也呈现复选框并允许多选；
- 1、2、7、12 个选项都按原数量显示；
- 无论点击顺序如何，`buildAnswers` 都按模型原始选项顺序拼接多选答案；
- 排他选项与普通选项按精确规则互斥；
- “无力”等非完整排他标签仍可与其他症状共同选择；
- 空选择不能提交；
- 无选项题的文本输入和语音能力保持不变；
- 测试不对动态轮数做新的断言，避免进入合作者范围。

### 13.3 导诊生产与科室消费矩阵

导诊测试分两层，两层都由我方负责：

1. **生产矩阵**：使用经评审的合成主诉和累积病史，验证 Diagnosis Agent/KG-only 路径经 resolver 后得到预期 `departmentCode`。用例覆盖 22 个已配置科室、一个已识别无目录科室、emergency、critical care 和 unmapped，并包含“两条明显不同主诉不能同时落入某个固定默认科室”的专项断言；
2. **消费矩阵**：直接固定 canonical 结果，隔离验证患者投影、医生目录、预约和内部派单不会串科；其中 `ambiguous` 只作为历史/异常多科输出的兼容场景。

| 固定病例结果 | 我方必须产生的行为 |
|---|---|
| `departmentCode=pediatric_surgery` | 只返回/显示小儿外科四位医生 |
| `departmentCode=pediatrics` | 只返回/显示小儿科四位医生；消化、呼吸、肾脏仅参与组内排序 |
| `departmentCode=child_health` | 只返回/显示儿童保健科四位医生，不承接急腹症兜底 |
| `departmentCode=neonatology` | 只返回/显示新生儿科四位医生，页面不根据年龄自行改科 |
| `departmentCode=gynecology` | 只返回/显示妇科四位医生，页面不根据性别或腹痛自行改科 |
| `gastroenterology`、`general_surgery`、`gastrointestinal_surgery`、`hepatobiliary_surgery` 或 `colorectal_surgery` | GET 返回 200 和空 `doctors`，显示该正式科室暂无可预约医生，不跨科回退 |
| “小儿外科/儿外科”“小儿科/儿科”等同 code 别名 | 精确映射为同一个 canonical code，返回同一目录 |
| “消化内科”与“小儿科”、“胃肠外科”与“普通外科” | 分别保持不同 code；前者无目录时不得显示后者医生 |
| “急诊/急诊科”或权威 `urgency=emergency` | 强制 `departmentCode=emergency`；即使同时出现 routine code 也不进入歧义判断，不提供新普通预约 |
| 同一分析命中两个不同 routine code | `departmentCode=null`，不按结果顺序猜测，不提供新预约 |
| 内部派单使用 `general_medicine` fallback | 患者结果和预约响应均不得显示该内部 fallback 或其医生 |
| `needs_clinician_review=true` 且没有已有预约 | 保留现有医生复核安全提示，不返回新医生号源，POST 不得新建预约 |
| `urgency=emergency`，即使科室代码是 routine | GET 仅可恢复已有预约且 `doctors=[]`；没有已有预约时 GET 拒绝，POST 不得新建常规预约 |
| 非急症但 `departmentCode=emergency` | 作为纵深防御，GET 仅可恢复已有预约且 `doctors=[]`；没有已有预约时 GET 拒绝，POST 不得新建常规预约 |
| `departmentCode=null` 或分析无法映射，且没有已有预约 | 前端不展示预约模块，直接调用后端固定返回不可预约 |
| `departmentCode=null` 或分析无法映射，但已有预约 | GET 返回 200、预约快照和空 `doctors`，外层科室从预约快照构造；只展示历史预约摘要，不允许新增或改约 |
| POST 提交其他科室 `doctorCode` | 后端拒绝并且数据库没有预约或派单副作用 |

固定 fixture 只能证明消费逻辑，不能代替生产矩阵。代表性主诉集由我方维护，只使用合成病例并记录经业务医生评审的预期科室；这是普通验收数据，不新增 baseline 或发布 gate。

### 13.4 Playwright 真实浏览器端到端验证

仓库已有 `app/web/playwright.config.ts`、隔离 FastAPI 启动器和 `npm run test:e2e`，会运行构建后的 Vite 页面与真实 Chromium。本次扩展现有套件，不用 jsdom 或纯 API 测试冒充浏览器验收，也不新建发布 gate。

自动化场景至少包含：

1. 新增数据驱动的 `patient-department-routing` 场景：正式患者登录/注册 → 输入经评审的合成主诉 → 按 Critical 输出完成必要追问 → 提交 → 轮询分析 → 结果页；逐例断言网络响应 `departmentCode`、页面科室名、同科医生与预约/空状态。这组测试不得预先填入最终 code；
2. 使用隔离测试后端的确定性分析 fixture 跑完 22 个 canonical code 的结果与预约纵切：每科只出现本组可核验医生，其他科室医生不可见；无目录科室为稳定空状态，emergency、critical care、null、ambiguous 和内部 `general_medicine` 都不产生普通号源；
3. 正式患者预约全链：选择医生和时间 → 确认 → 刷新恢复 → 退出再登录恢复；预约 API 失败时分析摘要仍然存在；
4. 两个独立 browser context 并发抢同一医生同一时段，只有一个成功；POST 超时后页面先 GET 恢复已落库预约，不重复创建；
5. 患者预约公开医生 A、内部派单给账号医生 B 时，患者页面只显示 A；跨患者病例、跨科 `doctorCode`、过去时段和急症直接 POST 全部拒绝且无副作用；
6. 医生电子病历在待接诊、接诊中、已完成三种状态保持相同章节顺序，完整断言患者信息、主诉、现病史、问诊记录、系统拟诊、建议项目和医生最终结论，并走完自动保存、完成和修订；
7. 追问表示层验证旧 `expects=single` 也显示 checkbox、同时选两项、排他项互斥、空选择不可提交、答案按原选项顺序提交和文本输入保持可用；不断言追问轮数或模型何时结束；
8. 已有预约后分析状态变为 emergency、`needs_clinician_review=true`、null 或 unmapped 时，浏览器仍恢复历史预约快照，但安全/复核提示占主导、`doctors=[]`，且不得新建、更换或改约；
9. 新页面在患者 375/768/1440 宽度和医生 1024/1440 宽度下无水平溢出，主操作可见可点，表格与卡片可滚动访问；测试收集非预期 `pageerror`、console error 和失败网络请求。

Playwright 的确定性 fixture 只能存在隔离启动器、临时数据库或测试 provider 中，不新增生产测试接口，不让生产路由导入 fixture，也不绕过正式账号认证、CSRF、病例归属和后端预约校验。

### 13.5 人工浏览器验收

- 使用已确认的两个效果稿逐项对照结构、信息层级、间距、文字截断和可读性，不做像素 baseline；
- 使用患者和医生测试账号逐页走查新功能，并检查键盘操作、焦点、滚动、遮挡、浏览器控制台和网络错误；
- 逐科查看 57 位医生的姓名、职称、正式科室、擅长、匹配理由和时段，重点确认不串科、不用擅长标签冒充正式科室；
- 在目标 KG、索引和模型环境中使用同一批经评审合成主诉，从真实患者输入走到最终科室与医生列表；任何分科、规范化、投影、串科或预约错误都归我方修正。

## 14. 实施顺序与预计文件

书面规格批准后，再编写逐步实施计划。建议实施顺序：

1. 先统一 canonical department taxonomy/resolver，修正 Diagnosis 路由 Prompt、路由相关 KG-only 输出、患者投影与内部派单的解析漂移，并建立导诊生产/消费矩阵；
2. 补严格 DTO、V6 迁移，以及 22 个正式科室、57 位医生的只读目录；
3. 扩展医生详情并完成统一电子病历正文；
4. 实现预约 repository/service/API 与患者结果页；
5. 等对方“取消三轮上限/主动停止/动态结束”的重叠差异合并稳定后，做局部多选改造；
6. 运行后端、前端与 Playwright 真实浏览器测试，并按患者端/医生端逐页人工验收；
7. 在目标模型/KG/索引环境中跑完经评审的合成多主诉用例集，修正从医学路由到页面预约的任何全链错误。

预计涉及但不在本设计阶段修改的区域：

- 医生端：`app/web/src/features/doctor/DoctorShell.tsx`、`IntakeCanvas.tsx`、`ConsultationWorkspace.tsx`、`AssessmentPlan.tsx`、医生 API 类型与 `doctor.css`；
- 患者端：结果页组件、患者 API client/contract、`PatientClarificationChat.tsx`；
- 后端：Diagnosis 路由 Prompt/runtime、路由相关 KG 适配、canonical department resolver、医生详情 contract/assembler、患者结果投影、预约 catalog/repository/service/routes、数据库 schema 与迁移测试；
- 浏览器测试：`app/web/e2e` 现有 Playwright 配置、隔离启动器、正式患者 fixture、导诊/预约/电子病历场景；
- 新的展示组件宜按职责拆分为统一病历组件、临床结果映射器和预约医生卡片，避免继续扩大现有页面文件。

实施不得顺手重构无关模块，也不得改动 `.worktrees/full-book-extraction` 或对方正在并行处理的无关文档/图谱工作区。但当前应用的路由 taxonomy、Diagnosis Prompt、KG 适配和索引接入属于我方范围；若与并行更改发生重叠，先保留双方修改并做非破坏性合并。

## 15. 验收标准

满足以下全部条件才算实现完成：

- 医生工作台外围视觉和操作保持现状，病例正文符合已确认的第一版电子病历设计；
- 病历包含姓名、年龄、性别、主诉、现病史、问诊记录、系统拟诊和建议诊疗项目；
- 三种病例状态结构一致，系统拟诊和医生最终结论清晰分离；
- 患者结果明确给出具体科室，并在 `needs_clinician_review=false`、非急症、可映射、已配置目录且未来三天有剩余号源时展示推荐医生；点击医生可查看完整三日排班，没有剩余号源时显示稳定空状态，需医生复核时继续保留现有复核保护且不开放新号源；
- `pediatric_surgery`、`pediatrics`、`child_health`、`neonatology` 与 `gynecology` 分别只展示自己的四位医生；已识别但未配置的科室显示空状态，任何情况都不跨科回退；
- 患者可以完成一次持久化预约，刷新后仍能恢复；
- 预约医生与内部派单医生完全隔离，患者结果与预约页面不展示内部医生；
- 所有有选项追问均允许多选，动态选项数量、自由文本和语音不受影响；
- 未修改动态追问轮数、主动停止和模型结束判断；
- 固定科室消费矩阵和经评审多主诉生产矩阵全部通过；从 Diagnosis/KG 路由、canonical resolver、结果投影到目录/预约的错误都由我方修复；
- `npm run test:e2e` 使用真实 Chromium 通过导诊、预约、电子病历、多选、权限、并发和响应式场景，且人工浏览器走查对照两个已确认效果稿；
- UI 不出现 Demo/模拟号源说明，但保留既有医疗安全提示；
- 权限、CSRF、隐私隔离、事务、唯一约束、迁移回滚和现有安全措施测试通过；
- 不引入未经具体失败场景证明必要的 hash、contract freeze、baseline 或 gate。

## 16. 后续医院系统接入

未来接入真实医院系统时，可以在不改变患者页面主流程的前提下替换两处边界：

1. 用医院医生主数据和排班/号源接口替换代码内公开医生目录与展示性排班；
2. 用医院医生唯一标识把患者预约医生与内部医生账号映射起来。

届时再根据医院接口能力增加取消、改约、支付、停诊、同步状态和外部预约流水号。本次不提前实现这些能力，也不为未知接口冻结契约。
