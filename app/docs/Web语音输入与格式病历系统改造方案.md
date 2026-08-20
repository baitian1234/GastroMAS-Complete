# 患者 Web 语音主诉与病例化技术方案（MVP）

> 状态：已实施；语音模型已升级为 Qwen3-ASR  
> 范围：仅患者 Web；不改微信小程序、医生端和现有 Agent/GraphRAG 流程。

## 1. 目标与边界

本期完成一条独立的患者主诉采集链路：患者用语音或文字描述不适，系统完成语音转写，患者确认文字后保存，并跳转到电子病例预览页。

病例 MVP 只展示四项：

1. 患者姓名：来自 `patient_profiles.display_name`；
2. 年龄：服务端根据 `patient_profiles.birth_date` 和病例创建日期计算；
3. 性别：来自 `patient_profiles.sex`；
4. 主诉症状：来自患者确认后的语音转写或手工文字。

本期不根据语音猜测姓名、年龄或性别，不自动提交现有完整问卷，也不在只有主诉时触发 Agent/GraphRAG 分析。病例先以 `draft` 保存，后续可继续接入危险信号问卷和正式提交链路。

## 2. 顶层架构

```mermaid
flowchart LR
    A["患者档案<br/>姓名 / 出生日期 / 性别"] --> F["FastAPI 病例服务"]
    B["React 患者 Web<br/>麦克风 / 文字输入"] --> C["MediaRecorder 音频"]
    C --> D["FastAPI STT 接口"]
    D --> E["可替换 STT Provider<br/>默认本地 Qwen3-ASR-1.7B"]
    E --> B
    B -->|"患者编辑并确认"| F
    F --> G["SQLite<br/>cases + answers + case_ownership"]
    G --> H["电子病例预览页<br/>姓名 / 年龄 / 性别 / 主诉"]
```

核心决策：

- 主链路采用 `getUserMedia + MediaRecorder` 录音，再上传到 FastAPI；不把浏览器 `SpeechRecognition` 作为唯一识别引擎，避免兼容性、隐私和结果不可复现问题。
- FastAPI 内定义 `SpeechToTextProvider` 接口。当前默认接本地 `Qwen3-ASR-1.7B`，重点利用其对带地域口音普通话的鲁棒性及请求级医学上下文；更广的方言支持只是附加能力。模型与计算设备通过环境变量配置。保留 `faster-whisper` 兼容 Provider，将来可增加合规云 STT Adapter，前端和业务接口不变。
- 始终保留文字输入。转写结果先回填到可编辑输入框，只有患者点击“发送”后才进入病例。
- 原始音频只在浏览器内存和服务端本次请求内短暂存在，不写 SQLite、不落长期文件、不写日志。

## 3. 患者 Web 交互

新增两条页面路由，并保留旧问卷路由兼容现有流程：

```text
/patient/complaint/:caseId       对话式主诉采集页
/patient/cases/:caseId/record    四字段电子病例页
```

交互顺序：

1. 患者在 `/patient` 点击“开始导诊”，系统创建 owned case；
2. 若出生日期或性别未完善，先提示补全个人资料，绝不从语音推断；
3. 进入对话页，系统气泡提示“请说说您现在哪里不舒服”；
4. 患者选择语音模式，点击录音、停止，页面显示计时与转写状态；
5. 转写文字出现在输入框中，患者可修改，也可直接使用文字模式；
6. 点击“发送”后保存主诉并跳转电子病例页；
7. 病例页从后端重新读取四字段，刷新页面后仍可恢复，并提供“修改主诉”入口。

前端状态保持在 feature-local hook 中：

```text
idle → requesting_permission → recording → transcribing → review → saving → done
                                                        ↘ error / text fallback
```

## 4. 后端接口契约

### 4.1 语音转写

```http
POST /api/v1/patient/cases/{caseId}/speech/transcriptions
Content-Type: multipart/form-data
Idempotency-Key: ...

audio=<Blob>
language=zh-CN
durationMs=...
```

```json
{
  "text": "我从昨晚开始右下腹疼痛，还有一点恶心",
  "language": "zh-CN",
  "durationMs": 12600
}
```

该接口只识别语音，不修改病例。它必须验证患者登录、病例 ownership、病例仍为 `draft`、真实音频格式、大小和时长。

### 4.2 确认并保存主诉

```http
PUT /api/v1/patient/cases/{caseId}/intake
If-Match: "case-{caseId}-r{revision}"
Idempotency-Key: ...

{
  "chiefComplaint": "我从昨晚开始右下腹疼痛，还有一点恶心",
  "expectedRevision": 0,
  "inputMode": "voice"
}
```

服务端在同一事务中验证 ownership/revision，从患者档案读取姓名、出生日期和性别，计算周岁，然后同步写入：

| 病例字段 | 权威来源 | 存储位置 |
|---|---|---|
| 姓名 | `patient_profiles.display_name` | 通过 `case_ownership` 关联读取 |
| 年龄 | `patient_profiles.birth_date` | `cases.age`，并同步系统生成的 `answers.age` |
| 性别 | `patient_profiles.sex` | `cases.sex`，并同步系统生成的 `answers.sex` |
| 主诉症状 | 患者确认文本 | `cases.chief_complaint` 与 `answers.chief_complaint` |

响应直接返回四字段病例 DTO，前端不得提交或覆盖姓名、年龄、性别。

### 4.3 恢复病例预览

```http
GET /api/v1/patient/cases/{caseId}/medical-record
```

返回独立的 `PatientMedicalRecordView`：`caseId`、`patientName`、`age`、`sex`、`chiefComplaint`、`revision`、`updatedAt`。不修改现有严格 `PatientCaseView`，避免破坏旧 Web、微信小程序和医生端契约。

## 5. 工程改造范围

前端：

- `app/web/src/app/router.tsx`：增加两条患者路由；
- `PatientWelcome.tsx`：默认跳转主诉对话页；
- 新增 `PatientComplaintChat`、`VoiceComposer`、`PatientMedicalRecord` 和 `useVoiceRecorder`；
- `ApiTriageService`/contracts：增加转写、保存主诉和病例预览方法；
- `HttpClient`：增加保留 Cookie、CSRF、超时和错误契约的 `FormData` 上传能力，不手工设置 multipart boundary；
- `patient.css`：增加聊天气泡、录音状态和病例卡响应式样式。

后端：

- 新增 Provider 抽象、本地 Qwen3-ASR Adapter、兼容 Whisper Adapter 和 Fake Provider；
- `api_models.py`/`main.py`：增加三个严格接口契约；
- `service.py`：增加 owned/draft-only 的原子 `save_patient_intake`；
- `repository.py`：复用现有 `patient_profiles`、`case_ownership`、`cases` 和 `answers`，MVP 不做数据库迁移；
- `config.py`/HTTP 中间件：普通 JSON 请求继续保持 256 KB 上限，只对转写路由设置独立的受控音频上限。

## 6. 安全、隐私与限制

- 默认录音上限 60 秒、5 MB；优先 `webm/opus`，并按浏览器能力回退，服务端必须实际解码验证，不能只信扩展名或 MIME。
- 麦克风仅在患者点击后申请权限；停止、取消或页面卸载时关闭所有 media tracks。
- 生产部署必须使用 HTTPS；本地 `localhost` 可用于开发。
- 转写文本最大 2,000 字；空音频、无语音、格式错误、超时和服务不可用返回稳定错误码。
- 应用内将并行上传限制为 4 个、单次请求体读取限制为 30 秒，GPU 推理保持单槽且忙时快速失败；公网部署还必须在反向代理增加连接数与每 IP 限流，防止未认证慢上传持续占用入口槽位。
- 日志、审计事件和异常响应不得包含原始音频、完整转写文本、Provider 密钥或上游原始错误。
- 云 STT 只有在完成医疗数据授权、留存和数据传输评估后才能启用。

## 7. 验收标准

- 患者可以完成“录音 → 转写 → 编辑 → 发送 → 查看四字段病例”；
- 麦克风拒绝、浏览器不支持或 STT 失败时仍能文字发送；
- 姓名、年龄、性别均由服务端档案生成，篡改前端请求不能改变它们；
- 刷新病例页后内容仍存在，重复发送受 revision 和幂等保护；
- 原始音频不进入数据库、项目目录或日志；
- 只有主诉的病例保持 `draft`，不会错误触发现有问卷提交或 Agent 分析；
- 现有患者问卷、微信小程序、医生端和 API 测试保持通过。

## 8. 推荐实施顺序

1. 先实现后端 DTO、Fake STT Provider、病例保存事务及测试；
2. 实现 React 对话页、文字模式和病例预览；
3. 接入 MediaRecorder、权限/取消/重试状态；
4. 接入本地 Qwen3-ASR-1.7B，并用真实口音样本实测字符错误率、症状召回率与 GPU 延迟；
5. 完成患者 Web 端到端测试，再决定是否把病例接回完整问卷和 Agent 流程。

## 参考

- [MDN: getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia)
- [MDN: MediaRecorder](https://developer.mozilla.org/en-US/docs/Web/API/MediaRecorder)
- [MDN: SpeechRecognition](https://developer.mozilla.org/en-US/docs/Web/API/SpeechRecognition)
- [Qwen3-ASR 官方仓库](https://github.com/QwenLM/Qwen3-ASR)
- [Qwen3-ASR-1.7B 模型卡](https://huggingface.co/Qwen/Qwen3-ASR-1.7B)
- [faster-whisper（兼容回退）](https://github.com/SYSTRAN/faster-whisper)
