# GastroMAS 网页端

GastroMAS 网页端同时服务患者导诊与医生接诊。生产页面只连接仓库内的真实 FastAPI 服务：患者回答由服务端问卷驱动，分析任务进入持久化 worker，并使用合并医学知识图谱、知识索引和配置的 Agent 模式生成患者分流与医生接诊稿。

界面沿用医院确认的柔和医用青蓝体系：以 `#F7FAFD` 为页面基底、`#1677C9` 为导航和核心操作色，正文使用 `#333333`，分隔线和置灰控件使用 `#E2E8F0`。`#36B37E`、`#FF8C38`、`#E53935` 仅分别用于成功、提醒和危急状态。

## 本地启动

先按仓库根目录 `README.md` 启动后端，确认以下地址返回 `status=ready`：

```bash
curl -s http://127.0.0.1:8000/api/v1/health/ready
```

再启动网页端：

```bash
cd web
npm install
npm run dev
```

默认访问 [http://127.0.0.1:5173](http://127.0.0.1:5173)。Vite 会把同源 `/api/v1` 请求代理到本机后端；可通过 `GASTROMAS_E2E_API_PORT` 为隔离测试指定其他后端端口。

## 页面路由

- `/`：患者 / 医生身份入口。
- `/patient`：患者导诊起点。
- `/patient/triage/:caseId`：服务端问卷。
- `/patient/review/:caseId`：提交前核对。
- `/patient/result/:caseId`：分析进度、失败恢复与最终分流。
- `/doctor`：医生登录与候诊队列。
- `/doctor/cases/:caseId`：接诊稿、接诊记录、完成、修订与反馈。

旧的 `/demo` 合成场景入口已经删除，未知路由统一回到身份入口。

## 真实数据链路

- 患者和医生使用后端的同一份病例、revision、ETag 与幂等操作状态。
- Web 会话由 HttpOnly Cookie 保存；变更请求同时校验同源、CSRF、revision 和幂等键。
- 患者页面只接收分流投影，不获取候选诊断、机制、证据路径或医生记录。
- 医生详情展示患者故事、依据、机制、决策、信息缺口，以及经过清洗的 Agent、KG 和索引版本；不展示模型原始推理。
- 医生草稿按病例串行自动保存；并发更新会保留本地文本并要求核对最新服务端版本。
- 页面不把临床内容、访问码或身份令牌写入 `localStorage`。
- 真实运行数据来自 `backend/data/kg` 和后端数据库；不会读取 `data 2/` 中的医院病例、OCR、DOCX 或实验输出。

后端默认可用 `kg_only` 完全本地模式运行；配置模型密钥并显式启用 `agents` 后，同一接口会运行完整四阶段 Agent 链路。两种模式均不会回退到前端假分析。

## 验证

```bash
npm test -- --run
npm run lint
npm run typecheck
npm run build
npm run test:e2e
```

`test:e2e` 会启动隔离的真实 `kg_only` FastAPI、构建临时知识索引和数据库，再用 Playwright 覆盖患者到医生的完整 API 链路、鉴权与字段隔离、并发恢复及四个视口。首次缺少浏览器时运行：

```bash
npx playwright install chromium
```

测试使用的合成病例与内存模拟服务只保存在 `src/test/fixtures/`，不会被生产路由、Provider 或构建入口导入。
