# GastroMAS 双角色账户与自动分诊分配设计

## 目标

把当前“患者匿名单病例会话 + 医生全局访问码 + 未认领共享队列”升级为可持续本地测试和后续部署的完整双角色业务系统：患者与医生均可注册、登录、维护资料；患者账户可创建并查看多次导诊；分析完成后病例自动分配给合适且正在接诊的医生；医生只能查看分配给自己的病例，并完成接诊、修订、反馈和退回重分配。

## 现状与约束

- 保留已经通过验证的 FastAPI、SQLite WAL、幂等键、强 ETag、CSRF、Mini bearer、分析 Worker、KG 与知识索引架构。
- 现有 V3 匿名患者会话和医生访问码接口继续兼容，避免已有病例和测试资产失效，但新版 Web 与小程序不再使用它们。
- 正式账户会话仍使用 Web HttpOnly Cookie + CSRF、Mini 内存 bearer；客户端不持久化密码或 token。
- 医院病例、OCR、DOCX 和 `data 2/` 不进入账户库、运行时 KG 或测试种子。
- 本地 SQLite 文件继续强制普通文件、禁止符号链接并使用 `0600` 权限。

## 方案选择

### 方案 A：在现有会话表上直接增加用户名密码

改动最少，但 `patient_sessions.case_id` 的单病例语义与账户多病例语义冲突，迁移会迫使重建现有会话表并增加大量兼容分支。放弃。

### 方案 B：新增正式账户层，旧会话只作兼容（采用）

新增账户、资料、账户会话、病例所有权和病例分配表；鉴权先查正式账户会话，找不到时才查旧会话。新版客户端只调用正式账户 API。该方案能保持现有 758 项后端测试可迁移，数据边界清晰，也允许后续删除旧兼容层。

### 方案 C：一次性删除旧鉴权并重写全部接口

长期最干净，但会同时破坏已有客户端、测试和历史病例，回归风险过高。放弃。

## 数据模型 V4

### `accounts`

- `id`：UUIDv4。
- `role`：`patient | doctor`。
- `username`：原始展示用户名。
- `username_normalized`：小写规范化用户名，唯一。
- `password_hash`：包含参数和随机盐的 scrypt 编码，不存明文密码。
- `status`：`active | suspended | legacy_locked`。
- `failed_login_count`、`locked_until`：账户级登录锁定。
- `created_at`、`updated_at`、`password_changed_at`。

用户名只允许 3–32 位 ASCII 字母、数字、点、下划线和连字符；密码 10–128 字符，至少包含字母与数字，不把密码写入日志、响应、审计事件或幂等记录。

### `patient_profiles`

- `account_id`：唯一外键。
- `display_name`：1–50 字符。
- `phone`：规范化中国大陆手机号，唯一。
- `birth_date`：可选 ISO 日期。
- `sex`：`男 | 女 | 未知`。
- `emergency_contact_name`、`emergency_contact_phone`：可选。
- `created_at`、`updated_at`。

### `doctor_profiles`

- `account_id`：唯一外键。
- `display_name`、`phone`、唯一 `license_number`。
- `department_code`：`gastroenterology | general_surgery | pediatric_surgery | emergency | general_medicine`。
- `title`、`specialties_json`、`bio`。
- `verification_status`：`approved | suspended`。
- `accepting_new_cases`。
- `max_active_cases`：1–50，默认 8。
- `created_at`、`updated_at`。

医生注册必须提交机构邀请码。邀请码只来自 `GASTROMAS_DOCTOR_REGISTRATION_CODE`，启动时转成 HMAC 摘要保存在内存中，数据库不保存邀请码。邀请码正确时医生账户直接进入 `approved`，便于本地与医院内部测试；生产环境可关闭医生自注册。

### `account_sessions`

- `id`、`account_id`、`role`。
- `token_hash`、可选 `csrf_hash`，均只保存 HMAC 摘要。
- `channel`、`expires_at`、`revoked_at`、`created_at`、`last_seen_at`。

### `case_ownership`

- `case_id` 唯一外键。
- `patient_id` 外键。
- `created_at`。

该表避免重建 V3 `cases`，同时支持一个患者拥有多次导诊。

### `case_assignments`

- `id`、`case_id`、`doctor_id`。
- `status`：`assigned | accepted | declined | completed | superseded`。
- `department_code`、`reason`。
- `assigned_at`、`responded_at`。
- 同一病例最多一条 `assigned` 或 `accepted` 活跃记录。

## 注册、登录与资料 API

### 公共账户 API

- `POST /api/v1/auth/patients/register`
- `POST /api/v1/auth/patients/login`
- `POST /api/v1/auth/doctors/register`
- `POST /api/v1/auth/doctors/login`

注册成功即创建正式账户会话。Web 返回身份 DTO 并设置角色 Cookie；Mini 返回同样 DTO 和 bearer。重复用户名、手机号或执业证号统一返回 `ACCOUNT_ALREADY_EXISTS`，不在登录接口泄露账户是否存在。

### 患者 API

- `GET /api/v1/patient/me`
- `PATCH /api/v1/patient/me`
- `PUT /api/v1/patient/me/password`
- `GET /api/v1/patient/cases`
- 现有 `POST /api/v1/patient/cases` 在正式账户会话下创建病例并写入所有权，不再为每个病例发新会话。
- `DELETE /api/v1/patient/sessions/current` 同时支持正式和旧会话。

患者病例、答案、任务和结果接口必须通过 `case_ownership` 授权；外部患者访问统一返回 `RESOURCE_NOT_FOUND`。

### 医生 API

- `GET /api/v1/doctor/me`
- `PATCH /api/v1/doctor/me`
- `PUT /api/v1/doctor/me/password`
- `POST /api/v1/doctor/cases/{case_id}/decline`
- 现有队列、详情、接诊、保存、完成、修订与反馈接口使用正式医生账户 ID。
- `DELETE /api/v1/doctor/sessions/current` 同时支持正式和旧会话。

医生资料更新可调整个人简介、专长、是否接收新病例和容量；科室、执业证号与认证状态不能由普通资料更新任意篡改。

## 自动分配规则

分析 Worker 成功写入分析结果后，在同一 SQLite 事务中执行分配：

1. 从分析的 `triage_departments` 和患者安全分流结果得到标准科室代码。
2. 仅选择 `active + approved + accepting_new_cases` 的医生。
3. 排除已拒绝该病例的医生。
4. 当前负载为其 `assigned + accepted` 且病例未完成的数量；达到 `max_active_cases` 的医生不可选。
5. 优先精确科室，其次 `general_medicine`；急诊病例允许回退到任意已认证接诊医生。
6. 在同一匹配等级内按 `active_load / max_active_cases`、绝对负载、最早最近分配时间、医生 ID 排序，保证稳定且相对均衡。
7. 插入 `case_assignments(status='assigned')`。医生开始接诊时改为 `accepted` 并写入 `cases.claimed_by`；完成时改为 `completed`。
8. 医生拒绝时记录原因并改为 `declined`，随后立即重新选择其他医生。
9. 如果当前没有可用医生，病例保持待分配；新医生注册、医生恢复接诊或资料容量增加时自动补分配所有未分配病例。

医生队列只返回当前分配给该医生的待接诊病例，以及该医生已经接诊/完成的病例。未分配病例不会泄露给其他医生。

## 客户端体验

### Web 患者端

- `/patient/login`、`/patient/register`：克制的双页账户入口。
- `/patient`：患者首页，显示个人问候、开始新导诊、历史病例状态和已分配医生。
- `/patient/profile`：资料与密码修改。
- 未登录访问问卷或结果时回到患者登录；登录后可以恢复本人所有病例。

### Web 医生端

- `/doctor/login`、`/doctor/register`：用户名密码登录和机构邀请码注册。
- `/doctor`：显示医生姓名、科室、接诊开关、容量和仅属于自己的队列。
- `/doctor/profile`：资料、专长、接诊状态和密码修改。
- 队列空状态明确说明“等待患者完成导诊或当前未分配病例”，不再表现为系统没有数据。

### 微信小程序

- 新增患者登录/注册、患者病例首页、患者资料、医生登录/注册、医生资料页面。
- 首页角色按钮只导航到对应账户入口，不再匿名创建病例或弹出全局医生访问码。
- bearer 仍只在内存；小程序重启后重新登录，病例和资料从服务端恢复。

## 错误与安全

- 登录错误统一为 `AUTHENTICATION_FAILED`；注册重复为 `ACCOUNT_ALREADY_EXISTS`；邀请码错误为 `REGISTRATION_CODE_INVALID`。
- 密码哈希使用 scrypt 随机 16 字节盐，`N=16384, r=8, p=1, dklen=32`，比较使用 `hmac.compare_digest`。
- IP 级和账户级登录锁定同时生效，成功登录清零失败次数。
- 用户名、手机号、执业证号在写入前规范化；所有 API DTO `extra=forbid`。
- 患者不能选择医生或读取分配算法内部评分；医生不能读取未分配给自己的病例。
- 所有注册、登录、资料修改、密码修改、分配、接受、拒绝和完成动作写入不含密码与临床正文的审计事件。

## 本地测试账户与验收链路

提供 `backend/scripts/seed_local_accounts.py`，只允许 `development` 环境执行，幂等创建：

- 患者：`patient_demo / PatientDemo2026!`
- 医生：`doctor_demo / DoctorDemo2026!`
- 医生科室：消化内科，接诊开启，容量 8。

完整验收必须证明：患者登录或注册 → 创建病例 → 完成 9 题 → 分析成功 → 自动分配给 `doctor_demo` → 患者结果显示医生 → 医生登录后队列出现该病例 → 接诊、保存、完成、修订、反馈 → 患者历史病例显示完成。

## 测试门禁

- Repository V1/V2/V3→V4 迁移、schema contract、索引、外键、文件安全。
- 密码哈希、注册重复、登录锁定、Cookie/CSRF/Mini bearer、角色混淆。
- 多患者病例所有权与多医生队列隔离。
- 科室匹配、容量、均衡、拒绝重分配、无人可分配与恢复接诊补分配。
- Web 单测、类型、Lint、构建和真实 Playwright。
- Mini 契约、页面、语法和真实 API 链路。
- 现有 KG、Worker、幂等、并发和安全测试不得回退。
