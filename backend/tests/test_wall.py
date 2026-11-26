"""墙面铺装设计与按位交付的场景测试。

覆盖题目要求的验证点：纹理误转、洞口跨列、插座变更、现场少一块、
同位置重复扫码，以及无重叠、尺寸可制造、面积守恒与安装进度。
"""
from __future__ import annotations

import pytest

from app.db import SessionLocal
from app.models import WallPanel, WallPanelStatus
from app.services import wallgeom
from app.services.wallgeom import Opening, Rect, SocketZone, WallSpec

pytestmark = pytest.mark.asyncio


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def wall_id(client, tokens) -> int:
    r = await client.get("/api/walls", headers=H(tokens["designer"]))
    assert r.status_code == 200, r.text
    return r.json()["walls"][0]["id"]


async def detail(client, tokens, wid: int, role="installer") -> dict:
    r = await client.get(f"/api/walls/{wid}", headers=H(tokens[role]))
    assert r.status_code == 200, r.text
    return r.json()


def scheme_of(d: dict, strategy: str) -> dict:
    return next(s for s in d["schemes"] if s["strategy"] == strategy)


async def approve(client, tokens, wid, scheme_id, version, expect=200):
    r = await client.post(
        f"/api/walls/{wid}/schemes/{scheme_id}/approve",
        headers=H(tokens["installer"]),
        json={"wall_version": version},
    )
    assert r.status_code == expect, r.text
    return r


async def cut_panel(client, tokens, panel_id, **kw):
    r = await client.post(f"/api/wall-panels/{panel_id}/cut", headers=H(tokens["cutter"]), json=kw)
    assert r.status_code == 200, r.text
    return r.json()["panel"]


async def issue(client, tokens, code, key, expect=200):
    r = await client.post("/api/wall-panels/issue", headers=H(tokens["picker"]),
                          json={"scan_code": code, "idempotency_key": key})
    assert r.status_code == expect, r.text
    return r


async def install(client, tokens, code, key, expect=200, role="site"):
    r = await client.post("/api/wall-panels/install", headers=H(tokens[role]),
                          json={"scan_code": code, "idempotency_key": key})
    assert r.status_code == expect, r.text
    return r


# ---------------------------------------------------------------- 几何表示算例


async def test_geometry_model_decomposition_example():
    """样例：1200x2400 板中央开口 x400-800/y800-1600，剩余净面积 2,560,000mm²。

    矩形集合表示：全高左右条 + 中间上下条 = 4 个几何片，仍属同一块物理板。
    """
    pieces = wallgeom.rect_subtract(Rect(0, 0, 1200, 2400), [Rect(400, 800, 400, 800)])
    assert len(pieces) == 4
    assert sum(p.area for p in pieces) == 2_560_000
    # 全高左右条 + 中间上下条
    assert Rect(0, 0, 400, 2400) in pieces and Rect(800, 0, 400, 2400) in pieces
    assert Rect(400, 0, 400, 800) in pieces and Rect(400, 1600, 400, 800) in pieces
    # 几何片互不重叠
    for i, a in enumerate(pieces):
        for b in pieces[i + 1:]:
            assert a.intersect(b) is None


# ---------------------------------------------------------------- 例题两种排版


async def test_worked_example_two_layouts_preserved(client, tokens):
    """净墙 5000x2400、板 1200x2400、边条>=400、纹理竖向：两种排版都保留可比较。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    assert d["net_width_mm"] == 5000 and d["net_height_mm"] == 2400
    assert d["board_width_mm"] == 1200 and d["board_height_mm"] == 2400
    assert d["edge_min_mm"] == 400 and d["grain"] == "vertical"

    uniform = scheme_of(d, "uniform")
    full = scheme_of(d, "full_board")
    # 两种手工板列布局均保留
    assert uniform["columns"] == [1000] * 5
    assert full["columns"] == [700, 1200, 1200, 1200, 700]
    # 同用五张板，修宽次数不同：5 次 vs 2 次
    assert uniform["metrics"]["physical_boards"] == 5
    assert full["metrics"]["physical_boards"] == 5
    assert uniform["metrics"]["trim_cuts"] == 5
    assert full["metrics"]["trim_cuts"] == 2
    # 缝距不同
    assert uniform["seams"] == [1000, 2000, 3000, 4000]
    assert full["seams"] == [700, 1900, 3100, 4300]
    # 面积守恒：净铺装 = 墙面 - 洞口（洞口空白不计入，重叠不重复计）
    for s in (uniform, full):
        m = s["metrics"]
        assert m["area_balanced"] and m["overlap_free"]
        assert m["net_area_mm2"] == 5000 * 2400 - 1500 * 1000
        assert m["opening_area_mm2"] == 1500 * 1000
    # 物理板数 vs 几何片数：洞口把物理板拆成更多几何片
    assert full["metrics"]["geometry_pieces"] > full["metrics"]["physical_boards"]
    # 输出需现场确认的部位（贴洞口/临禁缝区的列）
    assert set(full["metrics"]["site_confirm_positions"]) == {1, 2, 3}


async def test_opening_spanning_columns_subtracted_per_panel(client, tokens):
    """洞口跨多列：拆出实际剩余板片而非抹掉整列；同一孔不在整墙上重复扣。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    panels = full["panels"]
    # 窗洞 x1700-3200 跨第 2/3/4 列（700-1900 / 1900-3100 / 3100-4300）
    affected = [p for p in panels if p["hole_ids"]]
    assert [p["col_index"] for p in affected] == [1, 2, 3]
    # 每列只扣自己那段，剩余板片保留（不是整列抹掉）
    assert affected[0]["pieces"]  # 列2: 洞占 x1700-1900
    cut_area = sum(lo["w"] * lo["h"] for p in affected for lo in p["leftovers"] if lo["kind"] == "opening_cutout")
    assert cut_area == 1500 * 1000  # 各段合计恰好一个洞口，不重复扣
    net = sum(p["net_area_mm2"] for p in panels)
    assert net == 5000 * 2400 - 1500 * 1000
    # 跨列开口两侧：列内几何片面积 + 裁块面积 + 修宽条 = 整板面积
    for p in affected:
        lo_area = sum(lo["w"] * lo["h"] for lo in p["leftovers"])
        assert p["net_area_mm2"] + lo_area == 1200 * 2400


async def test_opening_ending_on_column_boundary(client, tokens):
    """洞口边缘恰落在列缝上时不牵连相邻列。"""
    wid = await wall_id(client, tokens)
    r = await client.patch(
        f"/api/walls/{wid}/openings/O1", headers=H(tokens["designer"]),
        json={"w": 1400},  # x1700 + 1400 = 3100，恰为整板方案第 3/4 列分界
    )
    assert r.status_code == 200, r.text
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    affected = [p["col_index"] for p in full["panels"] if p["hole_ids"]]
    assert affected == [1, 2]
    assert full["metrics"]["area_balanced"]
    assert full["metrics"]["net_area_mm2"] == 5000 * 2400 - 1400 * 1000


# ---------------------------------------------------------------- 插座禁缝区


async def test_socket_zone_invalidates_old_layout(client, tokens):
    """横向 2000mm 加宽 100mm 插座禁缝区：旧均匀排版失效，整板排版可继续。"""
    wid = await wall_id(client, tokens)
    d0 = await detail(client, tokens, wid)
    v0 = d0["version"]
    r = await client.post(
        f"/api/walls/{wid}/socket-zones", headers=H(tokens["designer"]),
        json={"id": "S1", "label": "插座", "x": 2000, "width": 100},
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == v0 + 1

    d = await detail(client, tokens, wid)
    uniform = scheme_of(d, "uniform")
    full = scheme_of(d, "full_board")
    # 均匀排版缝线 2000 落入禁缝区 2000-2100（含边界）
    assert not uniform["feasible"]
    assert any(v["code"] == "seam_in_socket_zone" and v["seam"] == 2000 for v in uniform["violations"])
    # 整板排版缝线 700/1900/3100/4300 全部避开
    assert full["feasible"]

    # 旧标签页（基于 v1）提交 → 409 wall_changed，不能让旧图生效
    r = await approve(client, tokens, wid, full["id"], v0, expect=409)
    assert r.json()["detail"]["code"] == "wall_changed"
    # 当前版本下均匀排版因禁缝区不可批准
    r = await approve(client, tokens, wid, uniform["id"], d["version"], expect=409)
    assert r.json()["detail"]["code"] == "layout_invalid"
    # 整板排版可正常批准
    r = await approve(client, tokens, wid, full["id"], d["version"])
    assert r.json()["metrics"]["physical_boards"] == 5


# ---------------------------------------------------------------- 制造约束


async def test_grain_rotation_forbidden(client, tokens):
    """板材有纹理时禁止为省料旋转：需要横放板材才能覆盖的列必须拒绝。"""
    # 2400 高墙 + 1200x2400 板：超宽列旋转也放不下 → 直接不可制造
    wid = await wall_id(client, tokens)
    r = await client.post(
        f"/api/walls/{wid}/schemes", headers=H(tokens["designer"]),
        json={"strategy": "manual", "label": "超宽列", "columns": [2400, 2600]},
    )
    assert any(v["code"] == "panel_exceeds_board" for v in r.json()["violations"])

    # 1200 高墙：2400 宽列只能把板横放（纹理随之转 90°）→ 纹理墙禁止，素面墙允许
    async def mkwall(code, grain):
        r = await client.post(
            "/api/walls", headers=H(tokens["designer"]),
            json={"code": code, "name": code, "net_width_mm": 4800, "net_height_mm": 1200,
                  "grain": grain, "edge_min_mm": 400},
        )
        assert r.status_code == 200, r.text
        return r.json()["id"]

    wid_rot = await mkwall("W-ROT", "vertical")
    r = await client.post(
        f"/api/walls/{wid_rot}/schemes", headers=H(tokens["designer"]),
        json={"strategy": "manual", "label": "误转排版", "columns": [2400, 2400]},
    )
    scheme = r.json()
    assert any(v["code"] == "grain_rotation" for v in scheme["violations"])
    d = await detail(client, tokens, wid_rot)
    r = await approve(client, tokens, wid_rot, scheme["id"], d["version"], expect=409)
    assert r.json()["detail"]["code"] == "layout_invalid"
    assert any(v["code"] == "grain_rotation" for v in r.json()["detail"]["violations"])

    # 无纹理墙面允许旋转利用整板
    wid_ng = await mkwall("W-NG", "none")
    r = await client.post(
        f"/api/walls/{wid_ng}/schemes", headers=H(tokens["designer"]),
        json={"strategy": "manual", "columns": [2400, 2400]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["feasible"]


async def test_edge_strip_min_width(client, tokens):
    """任何边条宽度不得小于下限 400mm。"""
    wid = await wall_id(client, tokens)
    r = await client.post(
        f"/api/walls/{wid}/schemes", headers=H(tokens["designer"]),
        json={"strategy": "manual", "columns": [300, 1200, 1200, 1200, 1100]},
    )
    assert r.status_code == 200, r.text
    scheme = r.json()
    assert any(v["code"] == "edge_strip_too_narrow" and v["width"] == 300 for v in scheme["violations"])
    d = await detail(client, tokens, wid)
    r = await approve(client, tokens, wid, scheme["id"], d["version"], expect=409)
    assert r.json()["detail"]["code"] == "layout_invalid"


async def test_columns_must_cover_wall(client, tokens):
    """板列合计必须等于净宽，否则存在缝隙或重叠。"""
    wid = await wall_id(client, tokens)
    r = await client.post(
        f"/api/walls/{wid}/schemes", headers=H(tokens["designer"]),
        json={"strategy": "manual", "columns": [1000, 1000, 1000, 1000]},
    )
    assert any(v["code"] == "columns_not_covering" for v in r.json()["violations"])


# ------------------------------------------------------------- 墙面修订与重匹配


async def test_revision_rematch_cut_panels_and_surplus(client, tokens):
    """墙面修订只让未加工位置重新确认：已裁板保留真实尺寸，匹配不上列为余件。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    await approve(client, tokens, wid, full["id"], d["version"])

    d = await detail(client, tokens, wid)
    panels = {p["col_index"]: p for p in d["panels"]}
    # 裁两块：第 1 列实测 698（真实尺寸），第 4 列实测 1200
    p0 = await cut_panel(client, tokens, panels[0]["id"], measured_width_mm=698, measured_height_mm=2400)
    p3 = await cut_panel(client, tokens, panels[3]["id"])
    assert p0["measured_width_mm"] == 698

    # 设计员把窗洞从 x1700/w1500 移到 x3400/w800（只影响第 4 列）
    r = await client.patch(f"/api/walls/{wid}/openings/O1", headers=H(tokens["designer"]),
                           json={"x": 3400, "w": 800})
    assert r.status_code == 200, r.text
    version = r.json()["version"]
    # 边界编辑前后结果：净面积增加（洞口变小）
    for sid, after in r.json()["after"].items():
        before = r.json()["before"][sid]
        assert after["opening_area_mm2"] == before["opening_area_mm2"] - 700 * 1000

    # 批准预演：2 块重匹配（第 1/5 列几何未变）、1 块余件（已裁的第 4 列）、3 个新位置
    r = await client.get(f"/api/walls/{wid}/schemes/{full['id']}/approve-preview", headers=H(tokens["installer"]))
    pre = r.json()
    assert pre["feasible"] and pre["would_rematch"] == 2
    assert pre["would_surplus"] == 1 and pre["new_positions"] == 3

    r = await approve(client, tokens, wid, full["id"], version)
    res = r.json()
    assert len(res["adopted"]) == 2 and len(res["surplus"]) == 1 and len(res["new_panels"]) == 3

    d = await detail(client, tokens, wid)
    by_col = {}
    for p in d["panels"]:
        by_col.setdefault(p["col_index"], p)
    # 已裁的第 1 列保留原行与真实尺寸 698
    assert by_col[0]["id"] == p0["id"] and by_col[0]["measured_width_mm"] == 698
    assert by_col[0]["status"] == "cut"
    # 已裁的第 4 列成为余件，保留真实尺寸
    surplus = d["surplus_panels"]
    assert len(surplus) == 1 and surplus[0]["id"] == p3["id"]
    assert surplus[0]["measured_width_mm"] == 1200 and surplus[0]["status"] == "surplus"
    # 新位置生成新标签，待加工
    assert by_col[3]["status"] == "pending" and by_col[3]["id"] != p3["id"]
    # 余件不在出件清单中
    r = await issue(client, tokens, surplus[0]["code"], "surplus-scan", expect=409)
    assert r.json()["detail"]["code"] == "not_on_pick_list"


async def test_installed_position_locked_on_revision(client, tokens):
    """已安装位置不可被墙面修订改动；其余位置可重新确认。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    await approve(client, tokens, wid, full["id"], d["version"])
    d = await detail(client, tokens, wid)
    p0 = next(p for p in d["panels"] if p["col_index"] == 0)
    await cut_panel(client, tokens, p0["id"])
    await issue(client, tokens, p0["code"], "i-lock")
    await install(client, tokens, p0["code"], "s-lock")

    # 换一个列划分不同的手工排版 → 已安装位置不在其中 → 409
    r = await client.post(f"/api/walls/{wid}/schemes", headers=H(tokens["designer"]),
                          json={"strategy": "manual", "columns": [1000, 1000, 1000, 1000, 1000]})
    manual = r.json()
    d = await detail(client, tokens, wid)
    r = await approve(client, tokens, wid, manual["id"], d["version"], expect=409)
    assert r.json()["detail"]["code"] == "installed_position_conflict"

    # 墙面修订（移动洞口，不影响已安装的第 1 列）后重新批准同一排版 → 已安装板原地保留
    r = await client.patch(f"/api/walls/{wid}/openings/O1", headers=H(tokens["designer"]),
                           json={"x": 3400, "w": 800})
    version = r.json()["version"]
    r = await approve(client, tokens, wid, full["id"], version)
    assert r.status_code == 200
    d = await detail(client, tokens, wid)
    col0 = next(p for p in d["panels"] if p["col_index"] == 0)
    assert col0["id"] == p0["id"] and col0["status"] == "installed"


# ---------------------------------------------------------------- 扫码与进度


async def test_issue_install_flow_and_idempotency(client, tokens):
    """仓库只能按位置清单出件；现场扫码到具体位置；重复扫码幂等不重复生效。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    await approve(client, tokens, wid, full["id"], d["version"])
    d = await detail(client, tokens, wid)
    p = d["panels"][0]

    # 未知码 → 不在清单
    r = await issue(client, tokens, "WP-NOPE", "x0", expect=409)
    assert r.json()["detail"]["code"] == "not_on_pick_list"
    # 未裁切 → 不可出件
    r = await issue(client, tokens, p["code"], "x1", expect=409)
    assert r.json()["detail"]["code"] == "invalid_status"
    # 未出件 → 不可签收
    r = await install(client, tokens, p["code"], "x2", expect=409)
    assert r.json()["detail"]["code"] == "invalid_status"

    await cut_panel(client, tokens, p["id"])
    r = await issue(client, tokens, p["code"], "i-1")
    assert r.json()["panel"]["status"] == "issued" and not r.json()["already"]
    # 同键重扫 / 换键重扫都幂等，不重复出件
    assert (await issue(client, tokens, p["code"], "i-1")).json()["already"]
    assert (await issue(client, tokens, p["code"], "i-1b")).json()["already"]

    r = await install(client, tokens, p["code"], "s-1")
    assert r.json()["panel"]["status"] == "installed" and not r.json()["already"]
    # 同位置重复扫码（同板）：幂等返回，不重复签收
    assert (await install(client, tokens, p["code"], "s-1")).json()["already"]
    assert (await install(client, tokens, p["code"], "s-1b")).json()["already"]

    d = await detail(client, tokens, wid)
    assert d["progress"]["installed"] == 1 and d["progress"]["positions"] == 5
    # 扫码台账只记一次出件一次签收
    async with SessionLocal() as db:
        from sqlalchemy import select
        from app.models import WallScanEvent
        evs = (await db.scalars(select(WallScanEvent))).all()
        assert len([e for e in evs if e.kind == "issue"]) == 1
        assert len([e for e in evs if e.kind == "install"]) == 1


async def test_duplicate_install_same_position_rejected(client, tokens):
    """同位置重复扫码：另一块板试图签到已占用位置 → 409。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    await approve(client, tokens, wid, full["id"], d["version"])
    d = await detail(client, tokens, wid)
    p = d["panels"][0]
    await cut_panel(client, tokens, p["id"])
    await issue(client, tokens, p["code"], "i-dup")
    await install(client, tokens, p["code"], "s-dup")

    # 构造同位置另一块已出件的板（例如补做流程异常重发标签）
    async with SessionLocal() as db:
        twin = WallPanel(
            code=p["code"] + "-TWIN", wall_id=wid, scheme_id=p["scheme_id"],
            col_index=p["col_index"], pos_key=p["pos_key"],
            x_mm=p["x"], y_mm=p["y"], width_mm=p["w"], height_mm=p["h"],
            pieces=p["pieces"], net_area_mm2=p["net_area_mm2"], signature=p["signature"] + "x",
            status=WallPanelStatus.ISSUED,
        )
        db.add(twin)
        await db.commit()
    r = await install(client, tokens, p["code"] + "-TWIN", "s-twin", expect=409)
    assert r.json()["detail"]["code"] == "position_already_installed"


async def test_missing_panel_remake_flow(client, tokens):
    """现场少一块：原板保留真实记录，生成同位置补做件，装好后任务关闭。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    await approve(client, tokens, wid, full["id"], d["version"])
    d = await detail(client, tokens, wid)
    p = d["panels"][1]
    await cut_panel(client, tokens, p["id"])
    await issue(client, tokens, p["code"], "i-miss")

    r = await client.post(f"/api/wall-panels/{p['id']}/missing", headers=H(tokens["installer"]),
                          json={"reason": "现场少一块"})
    assert r.status_code == 200, r.text
    res = r.json()
    assert res["missing"]["status"] == "missing"
    repl = res["replacement"]
    assert repl["status"] == "pending" and repl["remake_of_id"] == p["id"]
    assert repl["pos_key"] == p["pos_key"] and repl["code"] != p["code"]  # 新标签
    assert repl["board_tag"]  # 补做件已锁定新来源板

    d = await detail(client, tokens, wid)
    assert d["progress"]["missing"] == 1 and d["progress"]["positions"] == 5
    task = d["remake_tasks"][0]
    assert task["status"] == "open"

    # 报缺的原板不能再出件/签收
    r = await issue(client, tokens, p["code"], "i-miss2", expect=409)
    # 补做件走完整流程后任务关闭、进度归位
    await cut_panel(client, tokens, repl["id"])
    await issue(client, tokens, repl["code"], "i-repl")
    await install(client, tokens, repl["code"], "s-repl")
    d = await detail(client, tokens, wid)
    assert d["remake_tasks"][0]["status"] == "closed"
    assert d["progress"]["installed"] == 1


# ---------------------------------------------------------------- 边界编辑与版本


async def test_opening_boundary_edit_recomputes(client, tokens):
    """拖动孔边：面积、禁缝区与裁件图从实际几何重算，返回编辑前后结果。"""
    wid = await wall_id(client, tokens)
    d0 = await detail(client, tokens, wid)
    r = await client.patch(f"/api/walls/{wid}/openings/O1", headers=H(tokens["designer"]),
                           json={"w": 1600})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == d0["version"] + 1
    for sid in body["before"]:
        before, after = body["before"][sid], body["after"][sid]
        assert after["opening_area_mm2"] == before["opening_area_mm2"] + 100 * 1000
        assert after["net_area_mm2"] == before["net_area_mm2"] - 100 * 1000
    # 越出墙面的拖动被拒
    r = await client.patch(f"/api/walls/{wid}/openings/O1", headers=H(tokens["designer"]),
                           json={"x": 4600, "w": 800})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "opening_out_of_wall"
    # 重叠开口被拒（避免空白重复计面积）
    r = await client.post(f"/api/walls/{wid}/openings", headers=H(tokens["designer"]),
                          json={"id": "O2", "label": "门洞", "x": 1800, "y": 800, "w": 500, "h": 500})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "openings_overlap"


async def test_wall_edit_optimistic_lock(client, tokens):
    """墙面编辑带版本乐观锁：旧页面基于旧版本的修改被拒。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    r = await client.patch(f"/api/walls/{wid}", headers=H(tokens["designer"]),
                           json={"base_version": d["version"] + 9, "edge_min_mm": 450})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "wall_changed"
    r = await client.patch(f"/api/walls/{wid}", headers=H(tokens["designer"]),
                           json={"base_version": d["version"], "edge_min_mm": 450})
    assert r.status_code == 200 and r.json()["version"] == d["version"] + 1


async def test_role_boundaries(client, tokens):
    """角色边界：设计员不能批准，安装负责人不能改图，现场不能裁切。"""
    wid = await wall_id(client, tokens)
    d = await detail(client, tokens, wid)
    full = scheme_of(d, "full_board")
    r = await client.post(f"/api/walls/{wid}/schemes/{full['id']}/approve",
                          headers=H(tokens["designer"]), json={"wall_version": d["version"]})
    assert r.status_code == 403
    r = await client.post(f"/api/walls/{wid}/socket-zones", headers=H(tokens["installer"]),
                          json={"id": "S9", "x": 100, "width": 50})
    assert r.status_code == 403
    await approve(client, tokens, wid, full["id"], d["version"])
    d = await detail(client, tokens, wid)
    p = d["panels"][0]
    r = await client.post(f"/api/wall-panels/{p['id']}/cut", headers=H(tokens["site"]), json={})
    assert r.status_code == 403
    r = await client.post("/api/wall-panels/install", headers=H(tokens["picker"]),
                          json={"scan_code": p["code"], "idempotency_key": "rb"})
    assert r.status_code == 403
