# 定尺构件加工与领料平台

把回收建材加工成项目定尺构件的加工 / 领料平台。**逐根排料、逐刀报工、按实际成品签收**：
相同总长度不代表可互换，成品不得跨越禁切区，每刀扣 5mm 锯缝，余料只有实际切出、量测合格且
≥1000mm 才取得独立可回用编号。

- 后端：FastAPI（Python 3.12）+ PostgreSQL 18
- 前端：Vue 3 + Vite + Pinia（含扫码枪 / 锯床模拟端）
- 交付：Dockerfile + docker-compose（一键启动），另有本地直跑脚本

---

## 1. 一键启动

### 1.1 Docker Compose（推荐）

```bash
docker compose up --build
# 打开 http://localhost:8000
```

Compose 会启动 PostgreSQL 18 与应用容器；首次启动自动建表并写入虚构库存与演示账号。
应用容器同时托管构建好的前端页面与 `/api`。

> 本仓库的 Docker 镜像在**当前开发容器内未实际构建**（该容器无 Docker 守护进程）。
> 等价的本地链路（PostgreSQL 18 + FastAPI + 构建后的 Vue）已实际运行并完成验证，见第 5 节。

### 1.2 本地直接运行（已实测）

前置：PostgreSQL 已运行在 `127.0.0.1:5432`（库/用户/密码 `ccdev`）。

```bash
./scripts/run_local.sh
# 打开 http://localhost:8000
```

脚本会：检查/创建 `cutplan` 库 → 建 venv 装依赖 → 构建前端 → 启动后端并托管前端。

前后端分离开发（可选）：

```bash
./scripts/dev_backend.sh          # http://localhost:8000
./scripts/dev_frontend.sh         # http://localhost:5173 （/api 代理到 8000，支持热更新）
```

重置演示数据：

```bash
./scripts/reset_db.sh && ./scripts/dev_backend.sh
```

---

## 2. 测试账号（虚构）

| 账号 | 密码 | 角色 | 可做操作 |
| --- | --- | --- | --- |
| `planner` | `planner123` | 项目负责人 / 工艺员 | 需求录入、排料比较、批准方案、生成领料单、项目签收 |
| `picker` | `picker123` | 领料员 | 扫码领料、确认锁定物理原材、退单 |
| `picker2` | `picker123` | 第二领料员 | 并发领料演示（两人领同一根） |
| `cutter` | `cutter123` | 锯切员 | 开切、分刀报工、结束并登记余料 |
| `inspector` | `inspector123` | 余料验收员 | 实测余料、判定是否取得可回用编号 |

如需在本会话内执行交互式命令，可在 Claude Code 提示符输入 `! command`（例如 `! docker compose up -d`），输出会回到会话。

---

## 3. 核心业务规则（系统如何落地）

| 规则 | 实现位置 |
| --- | --- |
| 原材按物理编号保存材质、等级、实测长度、缺陷禁切区 | `bars` 表；`models.py` |
| 排料逐根进行，禁切区把原材切成可用段，成品不得跨越 | `optimizer.py: BarSnapshot.segments / BarLayout` |
| 每刀扣 5mm 锯缝，切割自料头顺序推进 | `Placement.kerf_mm`、`_plan_segments()` |
| 方案逐根列出切割顺序、合格件、锯缝、预计余料 | `plans` / `plan_bars.segments`（`cut`/`offcut`/`defect`） |
| 两种目标：少领料优先 / 余料回用优先，并说明代价 | `optimizer.solve()` → `comparison.explanation` |
| 领料确认才锁定物理原材（行级锁，防两人领同一根） | `planning.confirm_pick_ticket()`（`SELECT … FOR UPDATE`） |
| 未领整材仍如实保留 | 方案 `untouched_bars`；库存不变 |
| 开切后取消订单不能返库成整材 | `planning.cancel_pick_ticket()`：未切返库、已切保持 `in_process` |
| 分刀报工幂等、防重复切同一件、强制顺序 | `execution.report_cut()`（唯一约束 + 幂等键 + `cut_no` 校验） |
| 成品、余料、损耗、锯缝与领出长度守恒 | `CutJob` 台账 + 每根 `conservation` 校验 |
| 预计余料不是库存；≥1000mm 实测验收才入可回用库 | `Remnant` 状态机；`accept_remnant()` |
| 报废/少切/实测偏短进入处理，由项目方确认补做，不改旧计划 | `ReworkTask`；缺件只在 `recompute_requirement_progress()` 呈现 |

---

## 4. 例题复现（题目算例）

库存：同等级 `6000mm ×2`、`4000mm ×1`；需求：`2500mm ×2` + `1500mm ×2`。

**少领料方案**（领出 10,000mm）

| 原材 | 切割顺序 | 成品 | 锯缝 | 余料 |
| --- | --- | --- | --- | --- |
| Y-A-6000-01 | 0–2500、2505–5005 | 2500×2 | 10 | 990（不足门槛） |
| Y-A-4000-01 | 0–1500、1505–3005 | 1500×2 | 10 | 990（不足门槛） |

**余料回用方案**（领出 12,000mm，多领 2000mm）

| 原材 | 切割顺序 | 成品 | 锯缝 | 余料 |
| --- | --- | --- | --- | --- |
| Y-A-6000-01 | 0–2500、2505–5005 | 2500×2 | 10 | 990（不足门槛） |
| Y-A-6000-02 | 0–1500、1505–3005 | 1500×2 | 10 | **2990（达回用门槛）** |

两案均满足当前订单；代价是少领料方案只剩两段不可回用小料，余料方案多领一根长料、少保留
一根完整长料（例中未领的整材仍如实保留）。可用脚本复现：

```bash
./scripts/reproduce_example.py     # 需后端已在 8000 端口运行
```

---

## 5. 验证方式与实测结论

### 5.1 后端场景测试（已实测通过：15 passed）

```bash
./scripts/run_tests.sh
```

覆盖题目要求的五类关键场景，并额外验证两条边界：

1. **两人领同一根**：两份方案含同一物理原材，先确认者锁定；后确认者返回 409 `bar_already_locked`，
   库存中该原材仅有一个持有者。
2. **禁切区恰在成品内部**：排料将成品避开禁切区（从缺陷段之后起切）；若事后补录缺陷使成品跨越，
   锯切报工被 409 `defect_zone_violation` 拒绝，且不扣料。
3. **切到一半退单**：已切原材保持 `in_process`、不返库成整材；未切整材 `available` 返库；
   生成 `cancel` 补做任务，已切成品仍作为实际产出保留。
4. **重复报工**：同一幂等键返回首次结果且不二次扣料；同一成品换键再报返回 `piece_already_cut`；
   乱序报工返回 `out_of_order`。
5. **实测余料不足门槛**：实测 820mm（或 990mm）低于 1000mm → 不生成可回用原材、按损耗登记，
   台账仍守恒；实测 ≥1000mm 则生成新的可用原材编号。
6. 附加：**预计余料不可提前验收**（409 `not_cut_yet`）；**签收缺件/拒收生成补做任务**且旧方案不改写；
   **退单后重排只补缺件**（已切成品抵扣需求，不重复生产）；**余料实测不得超过原材可登记剩余**。

### 5.2 前端 UI 全流程（已实测，Playwright 驱动真实浏览器）

```bash
cd scripts/ui && npm i && node flow.mjs   # 截图输出到 ui-shots/
```

在真实浏览器中跑通：新建例题需求 → 生成两方案并比较代价 → 批准 → 生成领料单 →
领料员扫码确认锁定 → 锯切员开切 → 两刀报工 → 重复报工被拦截 → 结束登记 990mm 余料 →
长度守恒平衡 → 验收员判为低于门槛不入库 → 物理库存与余料台账状态一致。
另有 `extra.mjs` 复现「两人领同一根」的 409 冲突与项目签收缺件/补做。

实测环境：Linux 容器内 PostgreSQL 18 + FastAPI + 构建后的 Vue；关键页面截图保存在 `docs/screenshots/`。

![排料比较](docs/screenshots/01-plans.png)

![领料锁定](docs/screenshots/02-picking.png)

![分刀报工与守恒](docs/screenshots/03-cutting.png)

![两人领同一根冲突](docs/screenshots/06-conflict.png)

![余料实测验收](docs/screenshots/07-remnant.png)

---

## 6. 目录结构

```
backend/
  app/
    main.py            # FastAPI 入口，托管前端静态文件
    models.py          # 物理原材/需求/方案/成品/余料/领料/锯切/签收/补做
    services/
      optimizer.py     # 逐根排料求解器（两目标 + 代价说明）
      planning.py      # 需求、排料、领料锁定与退单
      execution.py     # 开切、分刀报工、结束、余料验收、签收
      common.py        # 领域异常、编号、进度与库存快照
    routers/api.py     # REST API
    seed.py            # 虚构库存与演示账号
  tests/               # 场景测试
frontend/
  src/views/           # 需求/排料/领料/报工/余料/签收/库存/模拟端
  src/components/      # 原材切割可视化、方案卡片
scripts/               # 启停、测试、例题复现、UI 流程
docker-compose.yml · backend/Dockerfile
```

## 7. 主要 API（全栈项目，不要求 OpenAPI UI，FastAPI 自动生成 `/docs`）

`/api/auth/login` · `/api/requirements` · `/api/requirements/{id}/plans` · `/api/plans/{id}/approve`
· `/api/plans/{id}/pick-tickets` · `/api/pick-tickets/{id}/scan|confirm|cancel` · `/api/plan-bars/{id}/start`
· `/api/cut-jobs/{id}/report|close` · `/api/remnants/{id}/accept` · `/api/requirements/{id}/deliveries`
· `/api/inventory/bars` · `/api/inventory/remnants` · `/api/rework-tasks` · `/api/meta`

## 8. 设计取舍与边界

- 默认「同根同定尺」批量切割（换规格少、误切风险低）；当单根同规格无法完成排料时自动放宽为允许同根混切，
  并在方案 `policy` 字段标注 `fallback_mixed`，不会把可行需求误判为不可行。
- 「余料回用优先」只在「少领料长度 + 预算（默认 2000mm）」内搜索，避免为堆余料而无节制多领；预算可通过
  `CUTPLAN_REUSE_EXTRA_ALLOWANCE_MM` 配置。
- 锯缝固定 5mm、余料门槛固定 1000mm，均作为服务端硬约束（不接受前端传入）。
- 全流程写审计日志 `audit_logs`；库存/余料状态机只由实际动作推进，预计余料永不进入可售库存。
