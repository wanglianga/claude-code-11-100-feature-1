"""墙面铺装设计与按位交付的业务规则。

关键约束（与题目一一对应）：

* 几何表示统一为**矩形集合分解**（见 ``wallgeom.py``），设计员无需在算法间选择；
  一块物理板 = 一个 ``WallPanel`` = 唯一领料/交付标签，几何片永不单独开标签。
* 板材有纹理时禁止为省料旋转；开口不越出其所属板；边条宽度不小于下限；
  洞口空白不计入铺装面积，重叠板片不重复计面积（``compute_layout`` 强制）。
* 墙面每次编辑递增 ``version``；批准加工必须携带当前版本，旧标签页的
  提交返回 409 ``wall_changed``。
* 墙面修订只让尚未加工的位置重新确认：已裁板保留真实尺寸，按几何指纹
  重新匹配到仍可使用的位置，匹配不上列为余件；已安装位置不可变更。
* 仓库只能按批准的位置清单出件；现场扫码到具体位置，同位置不得重复签收。
"""
from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    PanelBoard,
    PanelBoardStatus,
    SchemeStatus,
    User,
    Wall,
    WallPanel,
    WallPanelStatus,
    WallRemakeTask,
    WallScanEvent,
    WallScheme,
    WallStatus,
)
from . import wallgeom
from .common import DomainError, audit, utcnow
from .wallgeom import Opening, Rect, SocketZone, WallSpec

ACTIVE_PANEL_STATUSES = (
    WallPanelStatus.PENDING,
    WallPanelStatus.CUT,
    WallPanelStatus.ISSUED,
    WallPanelStatus.INSTALLED,
)


# ------------------------------------------------------------------ converters


def wall_spec(wall: Wall) -> WallSpec:
    return WallSpec(
        net_width_mm=wall.net_width_mm,
        net_height_mm=wall.net_height_mm,
        board_width_mm=wall.board_width_mm,
        board_height_mm=wall.board_height_mm,
        grain=wall.grain,
        edge_min_mm=wall.edge_min_mm,
    )


def wall_openings(wall: Wall) -> list[Opening]:
    return [Opening(str(o.get("id")), str(o.get("label", o.get("id"))), int(o["x"]), int(o["y"]), int(o["w"]), int(o["h"])) for o in (wall.openings or [])]


def wall_sockets(wall: Wall) -> list[SocketZone]:
    return [SocketZone(str(z.get("id")), str(z.get("label", z.get("id"))), int(z["x"]), int(z["width"])) for z in (wall.socket_zones or [])]


def compute_wall_layout(wall: Wall, columns: list[int]) -> wallgeom.LayoutResult:
    return wallgeom.compute_layout(wall_spec(wall), [int(w) for w in columns], wall_openings(wall), wall_sockets(wall))


def panel_signature_dict(x: int, y: int, w: int, h: int, pieces: list[dict]) -> str:
    sig = wallgeom.panel_signature(Rect(x, y, w, h), [Rect(p["x"], p["y"], p["w"], p["h"]) for p in pieces])
    return repr(sig)


def pos_key_of(x: int, w: int) -> str:
    return f"{x}:{w}"


# --------------------------------------------------------------- serialization


def _panel_layout_dict(p: wallgeom.PanelLayout) -> dict:
    return {
        "col_index": p.col_index,
        "x": p.rect.x,
        "y": p.rect.y,
        "w": p.rect.w,
        "h": p.rect.h,
        "pieces": [r.to_dict() for r in p.pieces],
        "net_area_mm2": p.net_area,
        "hole_ids": p.hole_ids,
        "trim_cut": p.trim_cut,
        "opening_cuts": p.opening_cuts,
        "leftovers": p.leftovers,
        "needs_site_confirm": p.needs_site_confirm,
    }


def scheme_live_dict(wall: Wall, scheme: WallScheme) -> dict:
    """Scheme + live recomputed layout (always derived from the CURRENT wall)."""
    result = compute_wall_layout(wall, scheme.columns)
    return {
        "id": scheme.id,
        "label": scheme.label,
        "strategy": scheme.strategy,
        "columns": [int(w) for w in scheme.columns],
        "status": scheme.status,
        "wall_version": scheme.wall_version,
        "stale": scheme.wall_version != wall.version,
        "feasible": result.feasible,
        "violations": result.violations,
        "seams": result.seams,
        "metrics": result.metrics,
        "panels": [_panel_layout_dict(p) for p in result.panels],
        "created_at": scheme.created_at.isoformat() if scheme.created_at else None,
        "approved_at": scheme.approved_at.isoformat() if scheme.approved_at else None,
    }


def panel_row_dict(p: WallPanel) -> dict:
    return {
        "id": p.id,
        "code": p.code,
        "wall_id": p.wall_id,
        "scheme_id": p.scheme_id,
        "col_index": p.col_index,
        "pos_key": p.pos_key,
        "x": p.x_mm,
        "y": p.y_mm,
        "w": p.width_mm,
        "h": p.height_mm,
        "pieces": p.pieces,
        "net_area_mm2": p.net_area_mm2,
        "signature": p.signature,
        "board_id": p.board_id,
        "board_tag": p.board.tag if p.board else None,
        "leftovers": (p.board.leftovers or []) if p.board else [],
        "status": p.status,
        "needs_site_confirm": p.needs_site_confirm,
        "measured_width_mm": p.measured_width_mm,
        "measured_height_mm": p.measured_height_mm,
        "remake_of_id": p.remake_of_id,
        "cut_at": p.cut_at.isoformat() if p.cut_at else None,
        "issued_at": p.issued_at.isoformat() if p.issued_at else None,
        "installed_at": p.installed_at.isoformat() if p.installed_at else None,
        "note": p.note,
    }


async def wall_progress(db: AsyncSession, wall_id: int) -> dict:
    panels = (await db.scalars(select(WallPanel).where(WallPanel.wall_id == wall_id))).all()
    active = [p for p in panels if p.status in ACTIVE_PANEL_STATUSES]
    by_status = {s.value: 0 for s in WallPanelStatus}
    for p in panels:
        by_status[p.status] += 1
    installed = [p for p in active if p.status == WallPanelStatus.INSTALLED]
    return {
        "positions": len(active),
        "installed": len(installed),
        "issued": len([p for p in active if p.status == WallPanelStatus.ISSUED]),
        "cut": len([p for p in active if p.status == WallPanelStatus.CUT]),
        "pending": len([p for p in active if p.status == WallPanelStatus.PENDING]),
        "surplus": by_status[WallPanelStatus.SURPLUS.value],
        "missing": by_status[WallPanelStatus.MISSING.value],
        "percent": round(100 * len(installed) / len(active)) if active else 0,
        "site_confirm_pending": len(
            [p for p in active if p.needs_site_confirm and p.status != WallPanelStatus.INSTALLED]
        ),
    }


async def wall_detail_dict(db: AsyncSession, wall: Wall) -> dict:
    schemes = (
        await db.scalars(select(WallScheme).where(WallScheme.wall_id == wall.id).order_by(WallScheme.id))
    ).all()
    panels = (
        await db.scalars(select(WallPanel).where(WallPanel.wall_id == wall.id).order_by(WallPanel.col_index, WallPanel.id))
    ).all()
    approved = next((s for s in schemes if s.status == SchemeStatus.APPROVED), None)
    active = [p for p in panels if p.status in ACTIVE_PANEL_STATUSES]
    surplus = [p for p in panels if p.status == WallPanelStatus.SURPLUS]
    missing = [p for p in panels if p.status == WallPanelStatus.MISSING]
    remakes = (
        await db.scalars(select(WallRemakeTask).where(WallRemakeTask.wall_id == wall.id).order_by(WallRemakeTask.id.desc()))
    ).all()
    return {
        "id": wall.id,
        "code": wall.code,
        "name": wall.name,
        "project": wall.project,
        "net_width_mm": wall.net_width_mm,
        "net_height_mm": wall.net_height_mm,
        "board_width_mm": wall.board_width_mm,
        "board_height_mm": wall.board_height_mm,
        "grain": wall.grain,
        "edge_min_mm": wall.edge_min_mm,
        "openings": wall.openings or [],
        "socket_zones": wall.socket_zones or [],
        "version": wall.version,
        "status": wall.status,
        "schemes": [scheme_live_dict(wall, s) for s in schemes],
        "approved_scheme_id": approved.id if approved else None,
        "panels": [panel_row_dict(p) for p in active],
        "surplus_panels": [panel_row_dict(p) for p in surplus],
        "missing_panels": [panel_row_dict(p) for p in missing],
        "remake_tasks": [
            {
                "id": t.id,
                "panel_id": t.panel_id,
                "replacement_panel_id": t.replacement_panel_id,
                "reason": t.reason,
                "detail": t.detail,
                "status": t.status,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in remakes
        ],
        "progress": await wall_progress(db, wall.id),
    }


def _metrics_snapshot(wall: Wall) -> dict:
    """Per-scheme live metrics — used to show before/after a boundary edit."""
    out = {}
    for s in wall.schemes:
        r = compute_wall_layout(wall, s.columns)
        out[str(s.id)] = {
            "label": s.label,
            "net_area_mm2": r.metrics["net_area_mm2"],
            "opening_area_mm2": r.metrics["opening_area_mm2"],
            "geometry_pieces": r.metrics["geometry_pieces"],
            "physical_boards": r.metrics["physical_boards"],
            "total_cuts": r.metrics["total_cuts"],
            "feasible": r.feasible,
            "violation_count": len(r.violations),
        }
    return out


# -------------------------------------------------------------------- wall CRUD


async def create_wall(db: AsyncSession, *, data: dict, user: User) -> Wall:
    if data["net_width_mm"] <= 0 or data["net_height_mm"] <= 0:
        raise DomainError("墙面净尺寸必须为正数", code="invalid_wall")
    if data["edge_min_mm"] <= 0 or data["edge_min_mm"] > data["board_width_mm"]:
        raise DomainError("边条最小宽度不合法", code="invalid_edge_min")
    wall = Wall(
        code=data["code"],
        name=data["name"],
        project=data.get("project", ""),
        net_width_mm=data["net_width_mm"],
        net_height_mm=data["net_height_mm"],
        board_width_mm=data.get("board_width_mm", 1200),
        board_height_mm=data.get("board_height_mm", 2400),
        grain=data.get("grain", "vertical"),
        edge_min_mm=data["edge_min_mm"],
        openings=data.get("openings", []),
        socket_zones=data.get("socket_zones", []),
        version=1,
        created_by=user.id,
    )
    # 建墙即校验开口合法性
    errs = wallgeom.validate_openings(wall_spec(wall), wall_openings(wall))
    if errs:
        raise DomainError(errs[0]["message"], code=errs[0]["code"], extra={"violations": errs})
    db.add(wall)
    await db.flush()
    await audit(db, actor=user, action="wall.create", entity="wall", entity_id=wall.id,
                payload={"code": wall.code, "width": wall.net_width_mm, "height": wall.net_height_mm})
    return wall


async def _finish_edit(db: AsyncSession, wall: Wall, user: User, action: str,
                       payload: dict, before: dict) -> dict:
    """Bump the wall version and return per-scheme metrics before/after the edit."""
    wall.version += 1
    await db.flush()
    after = _metrics_snapshot(wall)
    await audit(db, actor=user, action=action, entity="wall", entity_id=wall.id,
                payload={**payload, "version": wall.version})
    return {"version": wall.version, "before": before, "after": after}


async def update_wall(db: AsyncSession, wall: Wall, *, data: dict, base_version: int, user: User) -> dict:
    wall = await _lock_wall(db, wall.id)
    if base_version != wall.version:
        raise DomainError(
            f"墙面已被他人修改（当前版本 v{wall.version}，你的页面基于 v{base_version}），请刷新后再改",
            code="wall_changed",
            extra={"current_version": wall.version},
        )
    before = _metrics_snapshot(wall)
    for field in ("net_width_mm", "net_height_mm", "board_width_mm", "board_height_mm", "grain", "edge_min_mm", "name", "project"):
        if field in data and data[field] is not None:
            setattr(wall, field, data[field])
    errs = wallgeom.validate_openings(wall_spec(wall), wall_openings(wall))
    if errs:
        raise DomainError(errs[0]["message"], code=errs[0]["code"], extra={"violations": errs})
    return await _finish_edit(db, wall, user, "wall.update", {"fields": sorted(data.keys())}, before)


async def add_opening(db: AsyncSession, wall: Wall, *, opening: dict, user: User) -> dict:
    wall = await _lock_wall(db, wall.id)
    openings = list(wall.openings or [])
    if any(str(o.get("id")) == str(opening["id"]) for o in openings):
        raise DomainError(f"开口编号 {opening['id']} 已存在", code="duplicate_opening")
    candidate = openings + [opening]
    errs = wallgeom.validate_openings(
        wall_spec(wall),
        [Opening(str(o["id"]), str(o.get("label", o["id"])), int(o["x"]), int(o["y"]), int(o["w"]), int(o["h"])) for o in candidate],
    )
    if errs:
        raise DomainError(errs[0]["message"], code=errs[0]["code"], extra={"violations": errs})
    before = _metrics_snapshot(wall)
    wall.openings = candidate
    return await _finish_edit(db, wall, user, "wall.opening.add", {"opening": opening}, before)


async def update_opening(db: AsyncSession, wall: Wall, *, opening_id: str, patch: dict, user: User) -> dict:
    """拖动孔边 / 修改洞口：面积、禁缝区与裁件图从实际几何整体重算。"""
    wall = await _lock_wall(db, wall.id)
    openings = [dict(o) for o in (wall.openings or [])]
    target = next((o for o in openings if str(o.get("id")) == str(opening_id)), None)
    if target is None:
        raise DomainError("开口不存在", code="opening_not_found")
    before_opening = dict(target)
    for k in ("x", "y", "w", "h", "label"):
        if k in patch and patch[k] is not None:
            target[k] = patch[k]
    errs = wallgeom.validate_openings(
        wall_spec(wall),
        [Opening(str(o["id"]), str(o.get("label", o["id"])), int(o["x"]), int(o["y"]), int(o["w"]), int(o["h"])) for o in openings],
    )
    if errs:
        raise DomainError(errs[0]["message"], code=errs[0]["code"], extra={"violations": errs})
    before = _metrics_snapshot(wall)
    wall.openings = openings
    result = await _finish_edit(db, wall, user, "wall.opening.update",
                                {"opening": opening_id, "from": before_opening, "to": target}, before)
    result["opening"] = target
    return result


async def delete_opening(db: AsyncSession, wall: Wall, *, opening_id: str, user: User) -> dict:
    wall = await _lock_wall(db, wall.id)
    openings = [dict(o) for o in (wall.openings or [])]
    kept = [o for o in openings if str(o.get("id")) != str(opening_id)]
    if len(kept) == len(openings):
        raise DomainError("开口不存在", code="opening_not_found")
    before = _metrics_snapshot(wall)
    wall.openings = kept
    return await _finish_edit(db, wall, user, "wall.opening.delete", {"opening": opening_id}, before)


async def add_socket_zone(db: AsyncSession, wall: Wall, *, zone: dict, user: User) -> dict:
    wall = await _lock_wall(db, wall.id)
    zones = list(wall.socket_zones or [])
    if any(str(z.get("id")) == str(zone["id"]) for z in zones):
        raise DomainError(f"禁缝区编号 {zone['id']} 已存在", code="duplicate_zone")
    if zone["width"] <= 0 or zone["x"] < 0 or zone["x"] + zone["width"] > wall.net_width_mm:
        raise DomainError("插座禁缝区必须落在墙面净宽范围内且宽度为正", code="zone_out_of_wall")
    before = _metrics_snapshot(wall)
    wall.socket_zones = zones + [zone]
    return await _finish_edit(db, wall, user, "wall.socket.add", {"zone": zone}, before)


async def delete_socket_zone(db: AsyncSession, wall: Wall, *, zone_id: str, user: User) -> dict:
    wall = await _lock_wall(db, wall.id)
    zones = [dict(z) for z in (wall.socket_zones or [])]
    kept = [z for z in zones if str(z.get("id")) != str(zone_id)]
    if len(kept) == len(zones):
        raise DomainError("禁缝区不存在", code="zone_not_found")
    before = _metrics_snapshot(wall)
    wall.socket_zones = kept
    return await _finish_edit(db, wall, user, "wall.socket.delete", {"zone": zone_id}, before)


# ---------------------------------------------------------------------- schemes


async def create_scheme(db: AsyncSession, wall: Wall, *, label: str, strategy: str,
                        columns: list[int] | None, user: User) -> WallScheme:
    spec = wall_spec(wall)
    if strategy == "uniform":
        cols = wallgeom.uniform_columns(spec)
        label = label or f"均匀分缝（{len(cols)} 列）"
    elif strategy == "full_board":
        cols = wallgeom.full_board_columns(spec)
        label = label or "整板居中 · 对称边条"
    elif strategy == "manual":
        if not columns:
            raise DomainError("手工排版需要给出各列宽度", code="columns_required")
        cols = [int(w) for w in columns]
        label = label or "手工排版"
    else:
        raise DomainError(f"未知排版策略 {strategy}", code="bad_strategy")
    scheme = WallScheme(
        wall_id=wall.id, label=label, strategy=strategy, columns=cols,
        wall_version=wall.version, created_by=user.id,
    )
    db.add(scheme)
    await db.flush()
    await audit(db, actor=user, action="wall.scheme.create", entity="wall_scheme", entity_id=scheme.id,
                payload={"wall": wall.code, "strategy": strategy, "columns": cols})
    return scheme


async def update_scheme(db: AsyncSession, wall: Wall, scheme: WallScheme, *,
                        columns: list[int], label: str | None, user: User) -> WallScheme:
    if scheme.status == SchemeStatus.APPROVED:
        raise DomainError("已批准排版不可直接改列；请新建方案或修订墙面后重新批准", code="scheme_locked")
    scheme.columns = [int(w) for w in columns]
    if label:
        scheme.label = label
    scheme.wall_version = wall.version
    await db.flush()
    await audit(db, actor=user, action="wall.scheme.update", entity="wall_scheme", entity_id=scheme.id,
                payload={"columns": scheme.columns})
    return scheme


# ------------------------------------------------------------------ approval


def _layout_position_rows(result: wallgeom.LayoutResult) -> list[dict]:
    rows = []
    for p in result.panels:
        pieces = [r.to_dict() for r in p.pieces]
        rows.append(
            {
                "col_index": p.col_index,
                "x": p.rect.x, "y": p.rect.y, "w": p.rect.w, "h": p.rect.h,
                "pieces": pieces,
                "net_area_mm2": p.net_area,
                "pos_key": pos_key_of(p.rect.x, p.rect.w),
                "signature": panel_signature_dict(p.rect.x, p.rect.y, p.rect.w, p.rect.h, pieces),
                "needs_site_confirm": p.needs_site_confirm,
            }
        )
    return rows


async def _allocate_boards(db: AsyncSession, wall: Wall, count: int) -> list[PanelBoard]:
    """FIFO lock available stock boards matching the wall's spec and grain."""
    if count <= 0:
        return []
    boards = (
        await db.scalars(
            select(PanelBoard)
            .where(
                PanelBoard.status == PanelBoardStatus.AVAILABLE,
                PanelBoard.width_mm == wall.board_width_mm,
                PanelBoard.height_mm == wall.board_height_mm,
            )
            .order_by(PanelBoard.id)
            .with_for_update()
        )
    ).all()
    usable = [
        b for b in boards
        if b.grain == wall.grain or wall.grain == "none"
    ]
    if len(usable) < count:
        raise DomainError(
            f"可用 {wall.board_width_mm}x{wall.board_height_mm}mm 板料不足：需要 {count} 张，"
            f"库存可用 {len(usable)} 张",
            code="insufficient_boards",
            extra={"need": count, "available": len(usable)},
        )
    return usable[:count]


async def approve_preview(db: AsyncSession, wall: Wall, scheme: WallScheme) -> dict:
    """Dry-run of approval: re-match / surplus / new positions, no writes."""
    result = compute_wall_layout(wall, scheme.columns)
    rows = _layout_position_rows(result)
    old_panels = (
        await db.scalars(
            select(WallPanel).where(
                WallPanel.wall_id == wall.id,
                WallPanel.status.in_(ACTIVE_PANEL_STATUSES),
            )
        )
    ).all()
    new_sigs = {r["signature"] for r in rows}
    installed_conflicts = [
        panel_row_dict(p) for p in old_panels
        if p.status == WallPanelStatus.INSTALLED and p.signature not in new_sigs
    ]
    pools: dict[str, list[WallPanel]] = {}
    for p in old_panels:
        pools.setdefault(p.signature, []).append(p)
    adopted = 0
    new_count = 0
    for r in rows:
        pool = pools.get(r["signature"])
        if pool:
            pool.pop(0)
            adopted += 1
        else:
            new_count += 1
    surplus = [
        p for pool in pools.values() for p in pool
        if p.status in (WallPanelStatus.CUT, WallPanelStatus.ISSUED)
    ]
    return {
        "feasible": result.feasible,
        "violations": result.violations,
        "installed_conflicts": installed_conflicts,
        "would_rematch": adopted,
        "would_surplus": len(surplus),
        "new_positions": new_count,
        "metrics": result.metrics,
    }


async def _lock_wall(db: AsyncSession, wall_id: int) -> Wall:
    """Lock the wall row (FOR UPDATE) and return its freshest state.

    Serializes edits/approvals against each other: the version check must be
    made against the locked row, not a possibly-stale snapshot.  Schemes are
    eagerly reloaded so async code never hits an expired relationship.
    """
    from sqlalchemy.orm import selectinload

    return await db.scalar(
        select(Wall)
        .where(Wall.id == wall_id)
        .options(selectinload(Wall.schemes))
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def approve_scheme(db: AsyncSession, wall: Wall, scheme: WallScheme, *,
                         wall_version: int, user: User) -> dict:
    """安装负责人批准加工。只让未加工位置进入新清单；已裁板按几何指纹重匹配。"""
    wall = await _lock_wall(db, wall.id)
    if wall_version != wall.version:
        raise DomainError(
            f"墙面已修订（当前 v{wall.version}，你看到的是 v{wall_version}），"
            "旧页面上的排版不能提交生效，请刷新确认当前墙面",
            code="wall_changed",
            extra={"current_version": wall.version},
        )
    result = compute_wall_layout(wall, scheme.columns)
    if not result.feasible:
        raise DomainError(
            "当前排版不满足制造约束：" + result.violations[0]["message"],
            code="layout_invalid",
            extra={"violations": result.violations},
        )
    rows = _layout_position_rows(result)

    old_panels = (
        await db.scalars(
            select(WallPanel).where(
                WallPanel.wall_id == wall.id,
                WallPanel.status.in_(ACTIVE_PANEL_STATUSES),
            ).with_for_update()
        )
    ).all()
    new_sigs = {r["signature"] for r in rows}
    conflicts = [p for p in old_panels if p.status == WallPanelStatus.INSTALLED and p.signature not in new_sigs]
    if conflicts:
        raise DomainError(
            f"墙面修订不能改动已安装位置：{len(conflicts)} 块已安装板的位置在新排版中不存在",
            code="installed_position_conflict",
            extra={"conflicts": [panel_row_dict(p) for p in conflicts]},
        )

    # 旧生效方案退场
    for s in wall.schemes:
        if s.status == SchemeStatus.APPROVED and s.id != scheme.id:
            s.status = SchemeStatus.SUPERSEDED

    # 按几何指纹收养旧板（含已安装/已裁/已出件/待加工），未匹配的已裁板列为余件
    old_by_sig: dict[str, list[WallPanel]] = {}
    for p in old_panels:
        old_by_sig.setdefault(p.signature, []).append(p)
    adopted: list[WallPanel] = []
    surplus: list[WallPanel] = []
    new_rows: list[dict] = []
    for row in rows:
        pool = old_by_sig.get(row["signature"]) or []
        panel = pool.pop(0) if pool else None
        if panel is not None:
            panel.scheme_id = scheme.id
            panel.col_index = row["col_index"]
            panel.needs_site_confirm = row["needs_site_confirm"]
            adopted.append(panel)
        else:
            new_rows.append(row)
    for pool in old_by_sig.values():
        for p in pool:
            if p.status == WallPanelStatus.PENDING:
                if p.board:
                    p.board.status = PanelBoardStatus.AVAILABLE
                    p.board.leftovers = []
                await db.delete(p)  # 未加工的规划行直接退场，释放板料
            else:
                p.status = WallPanelStatus.SURPLUS
                surplus.append(p)

    # 新位置：生成物理板行并锁定来源板（一张板 = 一块安装板 = 一张标签）
    boards = await _allocate_boards(db, wall, len(new_rows))
    created: list[WallPanel] = []
    for row, board in zip(new_rows, boards):
        board.status = PanelBoardStatus.RESERVED
        board.leftovers = [
            lo for p in result.panels if p.col_index == row["col_index"] for lo in p.leftovers
        ]
        code = await _next_panel_code(db, wall, row["col_index"])
        panel = WallPanel(
            code=code, wall_id=wall.id, scheme_id=scheme.id,
            col_index=row["col_index"], pos_key=row["pos_key"],
            x_mm=row["x"], y_mm=row["y"], width_mm=row["w"], height_mm=row["h"],
            pieces=row["pieces"], net_area_mm2=row["net_area_mm2"],
            signature=row["signature"], board_id=board.id,
            needs_site_confirm=row["needs_site_confirm"],
        )
        db.add(panel)
        created.append(panel)

    scheme.status = SchemeStatus.APPROVED
    scheme.wall_version = wall.version
    scheme.metrics = result.metrics
    scheme.approved_at = utcnow()
    wall.status = WallStatus.APPROVED
    await db.flush()
    await audit(db, actor=user, action="wall.scheme.approve", entity="wall_scheme", entity_id=scheme.id,
                payload={"wall": wall.code, "version": wall.version,
                         "adopted": len(adopted), "surplus": len(surplus), "new": len(created)})
    return {
        "scheme_id": scheme.id,
        "status": scheme.status,
        "wall_version": wall.version,
        "adopted": [p.id for p in adopted],
        "surplus": [panel_row_dict(p) for p in surplus],
        "new_panels": [p.id for p in created],
        "metrics": result.metrics,
    }


async def _next_panel_code(db: AsyncSession, wall: Wall, col_index: int) -> str:
    for _ in range(100):
        code = f"WP-{wall.code}-C{col_index + 1:02d}-{secrets.token_hex(2)}"
        exists = await db.scalar(select(WallPanel).where(WallPanel.code == code))
        if not exists:
            return code
    raise DomainError("面板编号生成失败，请重试", code="code_generation")


# ------------------------------------------------------------------ processing


async def _refresh_wall_status(db: AsyncSession, wall: Wall) -> None:
    progress = await wall_progress(db, wall.id)
    if progress["positions"] > 0 and progress["installed"] == progress["positions"]:
        wall.status = WallStatus.COMPLETED
    elif progress["installed"] > 0 or progress["issued"] > 0:
        wall.status = WallStatus.INSTALLING
    else:
        has_approved = await db.scalar(
            select(WallScheme).where(WallScheme.wall_id == wall.id, WallScheme.status == SchemeStatus.APPROVED)
        )
        wall.status = WallStatus.APPROVED if has_approved else WallStatus.DESIGN


async def cut_panel(db: AsyncSession, panel_id: int, *, measured_width_mm: int | None,
                    measured_height_mm: int | None, user: User) -> dict:
    panel = await db.get(WallPanel, panel_id)
    if panel is None:
        raise DomainError("安装板不存在", code="panel_not_found")
    if panel.status != WallPanelStatus.PENDING:
        raise DomainError(f"当前状态 {panel.status} 不可裁切（需要 pending）", code="invalid_status")
    wall = await db.get(Wall, panel.wall_id)
    if panel.board_id is None:  # 补做件可能尚无来源板
        boards = await _allocate_boards(db, wall, 1)
        panel.board = boards[0]
        await db.flush()
    board = panel.board
    mw = measured_width_mm if measured_width_mm is not None else panel.width_mm
    mh = measured_height_mm if measured_height_mm is not None else panel.height_mm
    if mw <= 0 or mh <= 0 or mw > board.width_mm or mh > board.height_mm:
        raise DomainError(
            f"实测 {mw}x{mh}mm 超出板料 {board.width_mm}x{board.height_mm}mm 可加工范围",
            code="measure_out_of_board",
        )
    if mw < wall.edge_min_mm:
        raise DomainError(f"实测宽度 {mw}mm 小于边条最小宽度 {wall.edge_min_mm}mm", code="edge_strip_too_narrow")
    panel.measured_width_mm = mw
    panel.measured_height_mm = mh
    panel.status = WallPanelStatus.CUT
    panel.cut_at = utcnow()
    board.status = PanelBoardStatus.CONSUMED
    await db.flush()
    await audit(db, actor=user, action="wall.panel.cut", entity="wall_panel", entity_id=panel.id,
                payload={"code": panel.code, "measured": [mw, mh], "board": board.tag})
    return {"panel": panel_row_dict(panel)}


async def _scan_event(db: AsyncSession, panel: WallPanel, kind: str, scan_code: str,
                      idempotency_key: str, user: User) -> WallScanEvent:
    existing = await db.scalar(
        select(WallScanEvent).where(WallScanEvent.panel_id == panel.id, WallScanEvent.kind == kind)
    )
    if existing is not None:
        return existing
    if idempotency_key:
        dup = await db.scalar(
            select(WallScanEvent).where(WallScanEvent.kind == kind,
                                        WallScanEvent.idempotency_key == idempotency_key)
        )
        if dup is not None:
            return dup
    ev = WallScanEvent(panel_id=panel.id, kind=kind, scan_code=scan_code,
                       idempotency_key=idempotency_key or secrets.token_hex(8), actor_id=user.id)
    db.add(ev)
    await db.flush()
    return ev


async def issue_panel(db: AsyncSession, *, scan_code: str, idempotency_key: str, user: User) -> dict:
    """仓库按批准的位置清单出件：扫面板标签，必须在清单内且已裁好。"""
    panel = await db.scalar(select(WallPanel).where(WallPanel.code == scan_code.strip()))
    if panel is None:
        raise DomainError(f"扫码 {scan_code} 不在任何位置清单中", code="not_on_pick_list")
    wall = await db.get(Wall, panel.wall_id)
    approved = await db.scalar(
        select(WallScheme).where(WallScheme.wall_id == wall.id, WallScheme.status == SchemeStatus.APPROVED)
    )
    if approved is None or panel.scheme_id != approved.id or panel.status == WallPanelStatus.SURPLUS:
        raise DomainError(f"{panel.code} 不在当前批准的位置清单中，仓库不得出件", code="not_on_pick_list")
    if panel.status == WallPanelStatus.ISSUED:
        ev = await _scan_event(db, panel, "issue", scan_code, idempotency_key, user)
        return {"panel": panel_row_dict(panel), "already": True, "event_id": ev.id}
    if panel.status != WallPanelStatus.CUT:
        raise DomainError(f"{panel.code} 状态为 {panel.status}，须先裁切合格才能出件", code="invalid_status")
    panel.status = WallPanelStatus.ISSUED
    panel.issued_at = utcnow()
    ev = await _scan_event(db, panel, "issue", scan_code, idempotency_key, user)
    await _refresh_wall_status(db, wall)
    await audit(db, actor=user, action="wall.panel.issue", entity="wall_panel", entity_id=panel.id,
                payload={"code": panel.code, "pos": panel.pos_key})
    return {"panel": panel_row_dict(panel), "already": False, "event_id": ev.id}


async def install_panel(db: AsyncSession, *, scan_code: str, idempotency_key: str, user: User) -> dict:
    """现场扫码签收至具体位置。同位置重复扫码被拒；同板重复扫幂等返回。"""
    panel = await db.scalar(select(WallPanel).where(WallPanel.code == scan_code.strip()))
    if panel is None:
        raise DomainError(f"扫码 {scan_code} 不在任何位置清单中", code="not_on_pick_list")
    wall = await db.get(Wall, panel.wall_id)
    if panel.status == WallPanelStatus.INSTALLED:
        ev = await _scan_event(db, panel, "install", scan_code, idempotency_key, user)
        return {"panel": panel_row_dict(panel), "already": True, "event_id": ev.id}
    if panel.status != WallPanelStatus.ISSUED:
        raise DomainError(f"{panel.code} 状态为 {panel.status}，须先由仓库出件", code="invalid_status")
    occupant = await db.scalar(
        select(WallPanel).where(
            WallPanel.wall_id == wall.id,
            WallPanel.pos_key == panel.pos_key,
            WallPanel.status == WallPanelStatus.INSTALLED,
            WallPanel.id != panel.id,
        )
    )
    if occupant is not None:
        raise DomainError(
            f"位置 {panel.pos_key} 已由 {occupant.code} 签收，同位置不得重复扫码",
            code="position_already_installed",
            extra={"occupant": occupant.code},
        )
    panel.status = WallPanelStatus.INSTALLED
    panel.installed_at = utcnow()
    ev = await _scan_event(db, panel, "install", scan_code, idempotency_key, user)
    # 补做件安装完成 → 关闭对应补做任务
    task = await db.scalar(
        select(WallRemakeTask).where(WallRemakeTask.replacement_panel_id == panel.id,
                                     WallRemakeTask.status == "open")
    )
    if task is not None:
        task.status = "closed"
        task.closed_at = utcnow()
    await _refresh_wall_status(db, wall)
    await audit(db, actor=user, action="wall.panel.install", entity="wall_panel", entity_id=panel.id,
                payload={"code": panel.code, "pos": panel.pos_key})
    return {"panel": panel_row_dict(panel), "already": False, "event_id": ev.id}


async def mark_missing(db: AsyncSession, panel_id: int, *, reason: str, user: User) -> dict:
    """现场少一块：原板保留真实记录，生成同几何补做件，不改写历史。"""
    panel = await db.get(WallPanel, panel_id)
    if panel is None:
        raise DomainError("安装板不存在", code="panel_not_found")
    if panel.status not in (WallPanelStatus.CUT, WallPanelStatus.ISSUED):
        raise DomainError("只有已裁出/已出件的板才能报缺", code="invalid_status")
    wall = await db.get(Wall, panel.wall_id)
    panel.status = WallPanelStatus.MISSING
    panel.note = (panel.note + " " if panel.note else "") + f"现场报缺：{reason}"

    try:
        boards = await _allocate_boards(db, wall, 1)
    except DomainError as exc:
        if exc.code != "insufficient_boards":
            raise
        boards = []  # 无库存时补做件先登记，裁切时再分配
    replacement = WallPanel(
        code=await _next_panel_code(db, wall, panel.col_index),
        wall_id=wall.id, scheme_id=panel.scheme_id, col_index=panel.col_index,
        pos_key=panel.pos_key, x_mm=panel.x_mm, y_mm=panel.y_mm,
        width_mm=panel.width_mm, height_mm=panel.height_mm,
        pieces=panel.pieces, net_area_mm2=panel.net_area_mm2, signature=panel.signature,
        needs_site_confirm=panel.needs_site_confirm, remake_of_id=panel.id,
    )
    if boards:
        replacement.board = boards[0]
        boards[0].status = PanelBoardStatus.RESERVED
        boards[0].leftovers = list(panel.board.leftovers or []) if panel.board else []
    db.add(replacement)
    await db.flush()
    task = WallRemakeTask(
        wall_id=wall.id, panel_id=panel.id, replacement_panel_id=replacement.id,
        reason="missing_on_site",
        detail=f"位置 {panel.pos_key} 的 {panel.code} 现场报缺（{reason}），补做件 {replacement.code}",
    )
    db.add(task)
    await _refresh_wall_status(db, wall)
    await audit(db, actor=user, action="wall.panel.missing", entity="wall_panel", entity_id=panel.id,
                payload={"code": panel.code, "replacement": replacement.code, "reason": reason})
    return {
        "missing": panel_row_dict(panel),
        "replacement": panel_row_dict(replacement),
        "task_id": task.id,
    }
