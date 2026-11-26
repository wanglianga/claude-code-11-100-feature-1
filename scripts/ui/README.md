# UI 流程校验（可选，需真实浏览器）

用 Playwright 驱动真实浏览器跑完整业务流程并截图。前置：后端已在 `http://127.0.0.1:8000` 运行。

```bash
./scripts/reset_db.sh                    # 干净演示数据
./scripts/dev_backend.sh &               # 启动后端（同时托管已构建前端）
cd scripts/ui
npm i
npx playwright install --with-deps chromium   # 首次安装浏览器（需 root 装系统库）
OUT_DIR=ui-shots node flow.mjs           # 主流程：排料→领料→报工→余料验收
OUT_DIR=ui-shots node extra.mjs          # 两人领同一根 + 项目签收缺件
OUT_DIR=ui-shots-wall node wallflow.mjs  # 墙面铺装：绘制→批准→修订→出件→签收→补做
```

脚本内的账号与密码见仓库根 `README.md`；每一步截图输出到 `OUT_DIR`。

## 本容器（无 root）实测说明

当前开发容器无 root，无法 `npx playwright install --with-deps` 安装系统库。实测时改为：

1. 从 Debian 软件源索引解析 chromium 运行所需共享库，下载 `.deb` 解包到
   `/tmp/chromelibs/root`（脚本见会话记录，约 140 个包）；
2. 下载 `fonts-noto-cjk` 解包到 `~/.fonts`（否则截图中文显示为方框）；
3. 以 `LD_LIBRARY_PATH=/tmp/chromelibs/root/usr/lib/x86_64-linux-gnu node wallflow.mjs`
   运行，全流程通过（`WALL FLOW OK`），截图见 `docs/screenshots/w0*.png`。

有 root 的环境按上文标准命令即可。
