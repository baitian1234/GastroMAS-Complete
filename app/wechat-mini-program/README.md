# GastroMAS 微信小程序

原生微信小程序客户端，连接仓库内的真实 GastroMAS API、持久化病例状态和图谱 Agent。患者端与医生端共用后端病例，但使用完全独立的最小权限会话。

## 已接入的真实链路

- 患者注册或登录正式账号，维护个人资料和多条病例历史，再读取服务端版本化问卷、保存与确认答案。
- 危险信号由服务端问卷的 `emergency` 元数据驱动，先立即展示安全提醒，再补完后续必答信息并提交。
- 提交后轮询真实分析任务，显示排队、分析、完成、失败与显式重试状态。
- 患者只接收科室、行动、准备事项和安全提醒，不接收医生推理字段。
- 医生注册或登录正式账号，查看审核与接诊状态，只读取自动分配给自己的队列与病例详情，并可开始接诊、退回重分配、自动保存和原子完成接诊。
- 完成后可修订接诊记录、初步判断和处置计划，并向 Agent 提交结构化反馈。
- 不在本地存储答案、临床文本或访问令牌；本地仅保存病例 ID、版本、ETag 和有界幂等操作 ID。

生产页面中不再包含固定场景、静态医学结果或本地病例模拟服务。

## 本地运行

先在仓库根目录启动真实后端，默认监听 `http://127.0.0.1:8000`。完整命令见根目录 `README.md`。小程序本地配置位于：

```text
miniprogram/config/runtime.js
```

开发者工具模拟器默认请求：

```text
http://127.0.0.1:8000/api/v1
```

然后用微信开发者工具导入当前目录：

```bash
/Applications/wechatwebdevtools.app/Contents/MacOS/cli open \
  --project "$PWD" \
  --port 9420 \
  --lang zh
```

提交到仓库的 `project.config.json` 始终开启合法域名校验。仅本机忽略的 `project.private.config.json` 可在开发者工具中把 `urlCheck` 设为 `false`，供模拟器访问回环地址。真机和发布版本必须使用 HTTPS 合法域名；发布环境从小程序扩展配置 `gastromasApiBaseUrl` 读取完整 `/api/v1` 地址，缺失或不是 HTTPS 时会拒绝启动。

患者端和医生端都使用用户名、密码注册或登录。医生注册还需输入后端环境变量 `GASTROMAS_DOCTOR_REGISTRATION_CODE` 对应的医院邀请码；新医生默认待审核，审核通过并开启接诊后才会参与自动分配。旧的 `GASTROMAS_DOCTOR_ACCESS_CODE` 接口仅作为后端兼容入口保留，不再是小程序主入口。

医院审核人员在后端目录使用 `scripts/manage_doctor_accounts.py` 的 `list`、`approve` 和 `reject` 命令处理新医生；具体命令见根目录 `README.md`。

本地联调可先在 `backend/` 执行：

```bash
.venv/bin/python scripts/seed_local_accounts.py \
  --database var/gastromas.sqlite3
```

然后分别使用 `patient_demo / PatientDemo2026!` 和 `doctor_demo / DoctorDemo2026!` 登录。患者提交并完成分析后，病例会按科室、审核状态、接诊开关、容量和当前负载自动进入医生队列。

## 自动验证

```bash
npm test
npm run check
GASTROMAS_DOCTOR_ACCESS_CODE='与后端一致的访问码' npm run test:real-api
```

测试覆盖：

- Mini 专用 marker 与 bearer 头；
- GET 有界重试和 mutation 禁止自动重试；
- 严格响应 DTO 与隐藏字段拒绝；
- 病例版本、强 ETag、幂等键和进程重启恢复；
- 服务端动态问卷、稳定选项代码、危险信号提醒；
- 分析任务轮询与显式重试；
- 医生登录、队列、详情、串行草稿保存、原子完成、三类修订与反馈；
- 页面视觉配色、基础交互与 JavaScript 语法。

`test:real-api` 不是 Mock 测试：它会访问本机真实后端，走通患者建档、9 题问卷、分析任务、医生接诊、修订与 Agent 反馈。

## 页面结构

| 页面 | 真实数据用途 |
| --- | --- |
| `pages/home/index` | 选择患者端或医生端 |
| `pages/account-login/index` | 患者 / 医生注册与登录 |
| `pages/patient-account/index` | 患者资料、病例历史、新建病例与恢复草稿 |
| `pages/patient-welcome/index` | 患者导诊说明 |
| `pages/patient-triage/index` | 渲染服务端问卷并保存答案 |
| `pages/patient-review/index` | 使用服务端标签确认答案并提交 |
| `pages/patient-result/index` | 轮询分析任务并展示患者安全投影 |
| `pages/doctor-queue/index` | 真实待接诊、需复核、接诊中与已完成队列 |
| `pages/doctor-intake/index` | 患者故事、优先补问、路由和依据路径 |
| `pages/doctor-consultation/index` | 串行自动保存与原子完成接诊 |
| `pages/doctor-result/index` | 结论、修订历史和 Agent 反馈 |

## 安全边界

- 小程序不直接读取 KG 文件，也不持有模型 API Key；所有图谱检索与 Agent 调用只在后端执行。
- 医院病例数据不在本仓库和客户端包中；本地开发只会产生使用者主动填写的开发病例。
- 生产发布必须启用 HTTPS、正式 AppID、合法域名、生产强密钥与安全 Cookie 配置。
- 系统用于导诊与医生复核辅助，不替代医生诊断；危险信号页面始终优先给出急救或急诊提示。

## 视觉规范

主色 `#1677C9`，成功 `#36B37E`，提醒 `#FF8C38`，危急 `#E53935`；页面底色 `#F7FAFD`，正文 `#333333`，次要文字 `#666666`，分割与禁用 `#E2E8F0`。辅助色只用于少量医疗状态提示。
