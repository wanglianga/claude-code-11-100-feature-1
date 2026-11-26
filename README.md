# 定尺构件加工与墙面铺装交付平台

把回收建材加工成项目定尺构件、并把再生饰面板按墙面位置铺装交付的加工平台。两个业务模块：

- **定尺加工（1D）**：逐根排料、逐刀报工、按实际成品签收。相同总长度不代表可互换，
  成品不得跨越禁切区，每刀扣 5mm 锯缝，余料只有实际切出、量测合格且 ≥1000mm 才取得独立可回用编号。
- **墙面铺装（2D）**：设计员绘制墙面净尺寸、开口矩形与插座禁缝区并编辑板列；安装负责人
  批准后生成每块安装板的尺寸、来源板号与墙面位置；仓库只按位置清单出件，现场扫码签到
  具体位置。装饰缝已在净尺寸中扣除，全程按板材净覆盖计算。

- 后端：FastAPI（Python 3.12）+ PostgreSQL 18
- 前端：Vue 3 + Vite + Pinia（含墙面 SVG 画布、扫码枪 / 锯床模拟端）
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
| `designer` | `designer123` | 墙面设计员 | 墙面绘制、板列与开口编辑、插座禁缝区维护 |
| `installer` | `installer123` | 安装负责人 | 批准加工、墙面修订再确认、现场缺件处理 |
| `site` | `site123` | 现场安装员 | 按位扫码签收 |
| `planner` | `planner123` | 项目负责人 / 工艺员 | 需求录入、排料比较、批准方案、生成领料单、项目签收 |
| `picker` | `picker123` | 领料员 | 扫码领料、确认锁定物理原材、退单；墙面按位置清单出件 |
| `picker2` | `picker123` | 第二领料员 | 并发领料演示（两人领同一根） |
| `cutter` | `cutter123` | 锯切员 | 开切、分刀报工、结束并登记余料；饰面板裁切报工 |
| `inspector` | `inspector123` | 余料验收员 | 实测余料、判定是否取得可回用编号 |

如需在本会话内执行交互式命令，可在 Claude Code 提示符输入 `! command`（例如 `! docker compose up -d`），输出会回到会话。

---

## 3. 核心业务规则（系统如何落地）

### 3.1 定尺加工模块（1D）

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

### 3.2 墙面铺装模块（2D）

| 规则 | 实现位置 |
| --- | --- |
| 几何表示统一为矩形集合分解：一块物理板可含多个几何片，但领料/交付标签只打在物理板上 | `wallgeom.py`（取舍说明见模块 docstring 与 `docs/design.md` 第 5 节） |
| 单孔求差 = 全高左右条 + 中间上下条；多孔顺序求差，集合差精确 | `wallgeom.rect_subtract()` |
| 排版是纯函数：板列 + 当前墙面 → 面板几何/缝线/裁切数/剩料/违规，拖动孔边即从实际几何重算 | `wallgeom.compute_layout()`；编辑响应带编辑前后快照 |
| 均匀分缝与整板对称边条两种手工布局均保留，同墙可比后选择 | `wallgeom.uniform_columns / full_board_columns`；`WallScheme` |
| 纹理板禁止为省料旋转；边条 ≥ 下限；板列合计 = 净宽；开口在墙内且互不重叠 | `compute_layout()` 违规项 `grain_rotation` / `edge_strip_too_narrow` / `columns_not_covering` / `openings_overlap` |
| 缝线不得落入插座禁缝区（含边界） | `seam_in_socket_zone` |
| 洞口空白不计入铺装面积；跨列开口各板只扣自己那段，同一孔不在整墙上重复扣 | 逐板求差 + `area_balanced` 不变量（净铺装 = 墙面 − 洞口） |
| 重叠板片不得重复计面积 | `pieces_overlap` 相交检查 + `overlap_free` 指标 |
| 墙面每次编辑版本 +1；批准必须携带当前版本，旧标签页提交 409 | `Wall.version` 乐观锁；`walls.approve_scheme()` → `wall_changed` |
| 墙面修订只让未加工位置重新确认：已裁板按几何指纹重匹配，匹配不上列为余件；已安装位置不可改 | `approve_scheme()` 收养/余件逻辑；`installed_position_conflict` |
| 仓库只能按批准的位置清单出件 | `walls.issue_panel()` → `not_on_pick_list` |
| 现场扫码签到具体位置；同板重扫幂等，同位置另一块板 409 | `walls.install_panel()` + 双唯一约束；`position_already_installed` |
| 现场少一块：原板保留真实记录，生成同位置补做件与补做任务 | `walls.mark_missing()`；`WallRemakeTask` |

---

## 4. 例题复现（题目算例）

### 4.1 定尺加工算例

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

### 4.2 墙面铺装算例（题目算例）

虚构资料（种子数据）：净墙 **5000×2400mm**，板料 **1200×2400mm**、纹理竖向，边条 ≥400mm；
窗洞 O1（x1700, y700, 1500×1000，横跨整板方案第 2/3/4 列）；装饰缝已在净尺寸中扣除。

**两种板列布局（同用 5 张板，缝距不同，均保留可比较）**

| 方案 | 板列 (mm) | 修宽 | 缝线位置 | 说明 |
| --- | --- | --- | --- | --- |
| A · 均匀分缝 | 1000×5 | **5 次** | 1000·2000·3000·4000 | 整面观感一致 |
| B · 整板居中对称边条 | 700/1200×3/700 | **2 次** | 700·1900·3100·4300 | 加工最少 |

**几何算例**：1200×2400 板中央开口 x400–800 / y800–1600，矩形集合分解为 4 片
（全高左右条 + 中间上下条），剩余净面积 **2,560,000mm²**；1 块物理板、4 个几何片、1 张标签。

**插座禁缝区**：随后在横向 2000mm 处加入宽 100mm 的禁缝区 → 方案 A 缝线 2000 落入禁区
（含边界）判 `seam_in_socket_zone` 不可批准；方案 B 缝线全部避开，可继续使用的旧排版只有 B。

**修订与重匹配**：批准 B 后裁板，再把窗洞移到 x3400/w800 重新批准 —— 几何未变的已裁板
（含实测 698mm 的第 1 列）原样保留，受影响的已裁板列为**余件**（真实尺寸保留、不在出件
清单），新位置生成新标签待加工；已安装位置若被改动则整体 409 `installed_position_conflict`。

---

## 5. 验证方式与实测结论

### 5.1 后端场景测试（已实测通过：31 passed）

```bash
./scripts/run_tests.sh
```

**定尺加工模块（15 项）**覆盖题目要求的五类关键场景，并额外验证两条边界：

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

**墙面铺装模块（16 项）**覆盖题目要求的全部验证点：

1. **两种板列布局**：均匀 5×1000（5 次修宽）与整板 700/1200×3/700（2 次修宽）同用 5 张板、
   缝距不同、面积守恒（净铺装 = 墙面 − 洞口），两案均保留可比较。
2. **几何算例**：1200×2400 板开口 x400–800/y800–1600 → 4 矩形片、净面积 2,560,000mm²、
   1 块物理板；几何片互不重叠。
3. **洞口跨列**：窗洞跨 3 列时各板只扣自己孔段（裁块面积合计恰为一个洞口，不重复扣），
   剩余板片保留而非整列抹掉；洞口边缘恰落列缝时不牵连相邻列。
4. **插座变更**：横向 2000mm 加 100mm 禁缝区 → 均匀方案缝线落入判违规、整板方案可用；
   旧标签页按旧版本提交 → 409 `wall_changed`；带违规批准 → 409 `layout_invalid`。
5. **纹理误转**：2400 宽列在纹理墙上判 `grain_rotation`（409），素面墙允许旋转；
   超板尺寸判 `panel_exceeds_board`。
6. **边条下限**：300mm 边条判 `edge_strip_too_narrow`；板列合计 ≠ 净宽判 `columns_not_covering`。
7. **修订重匹配**：已裁板保留真实尺寸（实测 698mm 原样保留）、几何未变位置自动收养、
   受影响已裁板列为余件且不在出件清单（扫余件码 → 409 `not_on_pick_list`）。
8. **已安装位置锁定**：换列划分不同的排版 → 409 `installed_position_conflict`；
   不影响已安装位置的修订可正常重批准。
9. **扫码与幂等**：未知码/未裁板出件 409；同键或换键重复出件、重复签收均幂等不重复生效；
   **同位置重复扫码**（另一块板签到已占用位置）→ 409 `position_already_installed`。
10. **现场少一块**：报缺生成同位置补做件（新标签、新来源板）与补做任务，补做件签收后任务关闭。
11. **边界编辑重算**：拖动孔边后各方案面积/几何片/裁切数按实际几何重算并返回编辑前后快照；
    越界拖动 409 `opening_out_of_wall`；重叠开口 409 `openings_overlap`。
12. **版本乐观锁与角色边界**：墙面编辑带 `base_version` 校验；设计员不可批准、
    安装负责人不可改图、现场不可裁切（均 403）。

### 5.2 前端 UI 全流程（已实测，Playwright 驱动真实浏览器）

```bash
cd scripts/ui && npm i && node flow.mjs   # 截图输出到 ui-shots/
```

在真实浏览器中跑通：新建例题需求 → 生成两方案并比较代价 → 批准 → 生成领料单 →
领料员扫码确认锁定 → 锯切员开切 → 两刀报工 → 重复报工被拦截 → 结束登记 990mm 余料 →
长度守恒平衡 → 验收员判为低于门槛不入库 → 物理库存与余料台账状态一致。
另有 `extra.mjs` 复现「两人领同一根」的 409 冲突与项目签收缺件/补做。

墙面铺装全流程（`wallflow.mjs`，真实浏览器，输出 `WALL FLOW OK`）：

```bash
cd scripts/ui && npm i && node wallflow.mjs   # 截图输出到 ui-shots-wall/
# 本容器无 root，chromium 系统库已解包到 /tmp/chromelibs/root：
# LD_LIBRARY_PATH=/tmp/chromelibs/root/usr/lib/x86_64-linux-gnu node wallflow.mjs
```

跑通：设计员比较两种板列布局 → 拖动洞口边缘触发重算（编辑前后快照）→ 加入插座禁缝区
使均匀排版判违规 → 安装负责人在旧标签页提交被 409 拒绝并自动刷新 → 当前版本批准 →
裁切 5 块 → 按清单出件 → 墙面修订后重批准（重匹配 2 / 新位置 3 / 余件 3）→ 新位置裁切出件 →
按位签收（同位置重复扫码幂等拦截）→ 现场少一块 → 补做件裁切/出件/签收 → 进度 5/5 完成。

实测环境：Linux 容器内 PostgreSQL 18 + FastAPI + 构建后的 Vue；关键页面截图保存在 `docs/screenshots/`。

![排料比较](docs/screenshots/01-plans.png)

![领料锁定](docs/screenshots/02-picking.png)

![分刀报工与守恒](docs/screenshots/03-cutting.png)

![两人领同一根冲突](docs/screenshots/06-conflict.png)

![余料实测验收](docs/screenshots/07-remnant.png)

![墙面绘制与排版比较](docs/screenshots/w01-design-compare.png)

![插座禁缝区使旧排版失效](docs/screenshots/w02-socket-invalidates.png)

![旧标签页提交被拒](docs/screenshots/w03-stale-tab.png)

![修订重匹配与余件](docs/screenshots/w04-rematch-surplus.png)

![按位签收完成](docs/screenshots/w05-completed.png)

![板片下钻裁件图](docs/screenshots/w06-panel-drilldown.png)

---

## 6. 目录结构

```
backend/
  app/
    main.py            # FastAPI 入口，托管前端静态文件
    models.py          # 物理原材/需求/方案/成品/余料/领料/锯切/签收/补做 + 墙面/排版/安装板/板料
    services/
      optimizer.py     # 逐根排料求解器（两目标 + 代价说明）
      planning.py      # 需求、排料、领料锁定与退单
      execution.py     # 开切、分刀报工、结束、余料验收、签收
      wallgeom.py      # 墙面几何引擎：矩形集合分解、板列生成、纯函数排版与校验
      walls.py         # 墙面业务：编辑版本锁、批准重匹配、裁切/出件/签收/缺件
      common.py        # 领域异常、编号、进度与库存快照
    routers/
      api.py           # 定尺加工 REST API
      walls.py         # 墙面铺装 REST API
    seed.py            # 虚构库存、板料、演示墙面与账号
  tests/               # 场景测试（test_scenarios.py + test_wall.py）
frontend/
  src/views/           # 需求/排料/领料/报工/余料/签收/库存/模拟端 + 墙面列表/绘制/批准/交付
  src/components/      # 原材切割可视化、方案卡片、墙面 SVG 画布、板片下钻抽屉
scripts/               # 启停、测试、例题复现、UI 流程（flow.mjs / extra.mjs / wallflow.mjs）
docker-compose.yml · backend/Dockerfile
```

## 7. 主要 API（全栈项目，不要求 OpenAPI UI，FastAPI 自动生成 `/docs`）

`/api/auth/login` · `/api/requirements` · `/api/requirements/{id}/plans` · `/api/plans/{id}/approve`
· `/api/plans/{id}/pick-tickets` · `/api/pick-tickets/{id}/scan|confirm|cancel` · `/api/plan-bars/{id}/start`
· `/api/cut-jobs/{id}/report|close` · `/api/remnants/{id}/accept` · `/api/requirements/{id}/deliveries`
· `/api/inventory/bars` · `/api/inventory/remnants` · `/api/rework-tasks` · `/api/meta`

墙面铺装：`/api/walls`（列表/新建）· `/api/walls/{id}`（详情/参数修订）·
`/api/walls/{id}/openings`（增/改/删，拖动孔边即调改接口）· `/api/walls/{id}/socket-zones` ·
`/api/walls/{id}/schemes`（均匀/整板/手工板列）· `/api/walls/{id}/schemes/{sid}/preview|approve-preview` ·
`/api/walls/{id}/schemes/{sid}/approve`（携带 wall_version）· `/api/wall-panels/{id}/cut` ·
`/api/wall-panels/issue|install`（扫码 + 幂等键）· `/api/wall-panels/{id}/missing` ·
`/api/wall-panels/boards/stock`

## 8. 设计取舍与边界

- 默认「同根同定尺」批量切割（换规格少、误切风险低）；当单根同规格无法完成排料时自动放宽为允许同根混切，
  并在方案 `policy` 字段标注 `fallback_mixed`，不会把可行需求误判为不可行。
- 「余料回用优先」只在「少领料长度 + 预算（默认 2000mm）」内搜索，避免为堆余料而无节制多领；预算可通过
  `CUTPLAN_REUSE_EXTRA_ALLOWANCE_MM` 配置。
- 锯缝固定 5mm、余料门槛固定 1000mm，均作为服务端硬约束（不接受前端传入）。
- 全流程写审计日志 `audit_logs`；库存/余料状态机只由实际动作推进，预计余料永不进入可售库存。
- 墙面几何统一为矩形集合分解（题目允许二选一，由实现者选定，设计员不在算法间选择）：
  一块物理板 = 一个对象一张标签，开口把它拆成多个几何片只用于计算与裁件图；
  取舍分析见 `docs/design.md` 第 5 节。
- 插座禁缝区按竖向通高条带建模、边界含端点（缝恰压边界也算落入），偏保守但现场更安全。
- 墙面编辑（净尺寸/开口/禁缝区/参数）一律递增版本并返回各方案编辑前后指标；
  批准、重匹配、出件、签收全部以当前版本与当前批准清单为准。
