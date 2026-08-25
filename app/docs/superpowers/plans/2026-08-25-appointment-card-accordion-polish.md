# 预约医生卡片折叠按钮优化 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将患者预约区标题改为“推荐预约医生名单”，并把医生卡片的排班入口改为固定文案、上下箭头反馈的轻量折叠按钮。

**Architecture:** 只修改 `PatientAppointmentPanel` 的展示文案、折叠按钮标记与对应 CSS，不改变医生目录、科室路由、号源生成或预约 API。组件继续使用现有 `expandedDoctorCode` 和 `aria-expanded` 作为唯一展开状态。

**Tech Stack:** React 19、TypeScript、CSS、Vitest、Testing Library。

---

### Task 1: 优化预约区标题与排班折叠按钮

**Files:**
- Modify: `app/web/src/features/patient/PatientAppointmentPanel.tsx`
- Modify: `app/web/src/features/patient/patient.css`
- Modify: `app/web/src/features/patient/PatientAppointmentPanel.test.tsx`
- Modify: `app/web/src/features/patient/PatientResult.test.tsx`
- Modify: `app/web/e2e/api-patient-doctor-flow.spec.ts`

- [ ] **Step 1: 写入失败测试**

将组件测试中的标题期望改为：

```ts
expect(await screen.findByRole('heading', { name: '推荐预约医生名单' })).toBeInTheDocument()
```

将排班按钮期望改为固定文案，并分别验证收起和展开状态：

```ts
const toggle = await screen.findByRole('button', { name: '未来三天排班' })
expect(toggle).toHaveAttribute('aria-expanded', 'false')
fireEvent.click(toggle)
expect(toggle).toHaveAttribute('aria-expanded', 'true')
```

- [ ] **Step 2: 运行测试并确认失败**

Run: `npm test -- --run src/features/patient/PatientAppointmentPanel.test.tsx src/features/patient/PatientResult.test.tsx`

Expected: FAIL，旧页面仍显示“未来三天推荐医生”，旧按钮包含医生姓名和“查看/收起”文案。

- [ ] **Step 3: 实现最小组件改动**

将标题设为：

```tsx
<h2 id="patient-appointment-title">推荐预约医生名单</h2>
```

将按钮改为固定文本、状态箭头和现有可访问状态：

```tsx
<button aria-expanded={expanded} type="button" onClick={onToggle}>
  <span>未来三天排班</span>
  <span className="appointment-doctor__chevron" aria-hidden="true">⌄</span>
</button>
```

CSS 以浅蓝背景、蓝色细边框、圆角、悬停态和箭头旋转呈现按钮；通过 `[aria-expanded="true"]` 将箭头旋转 180 度。

- [ ] **Step 4: 更新浏览器断言**

将 E2E 标题改为“推荐预约医生名单”，使用 `getByRole('button', { name: '未来三天排班' }).first()` 展开叶红卡片，并继续验证 `aria-expanded=true`、三日排班、预约确认和刷新恢复。

- [ ] **Step 5: 运行验证**

Run: `npm run test:run && npm run typecheck && npm run lint && npm run build`

Expected: 组件与全套前端测试通过，类型检查、lint、生产构建退出码均为 0。

Run: `GASTROMAS_E2E_API_PORT=18080 GASTROMAS_E2E_WEB_PORT=14173 npm run test:e2e -- --project=api-desktop --grep "a formal patient selects and recovers"`

Expected: 真实 Chromium 预约流程通过。
