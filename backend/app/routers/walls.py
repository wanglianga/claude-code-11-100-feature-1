"""墙面铺装设计与按位交付的 REST API。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..deps import current_user, require_roles
from ..models import PanelBoard, User, Wall, WallScheme
from ..services import walls as wallsvc
from ..services.common import DomainError

router = APIRouter(prefix="/api/walls", tags=["walls"])
# 面板操作独立前缀，避免与 /api/walls/{wall_id} 撞路由
panel_router = APIRouter(prefix="/api/wall-panels", tags=["wall-panels"])


def _conflict(exc: DomainError) -> HTTPException:
    return HTTPException(status_code=409, detail={"message": exc.message, "code": exc.code, **exc.extra})


async def _wall_or_404(db: AsyncSession, wall_id: int) -> Wall:
    wall = await db.get(Wall, wall_id)
    if wall is None:
        raise HTTPException(404, "墙面不存在")
    return wall


async def _scheme_or_404(db: AsyncSession, wall: Wall, scheme_id: int) -> WallScheme:
    scheme = await db.get(WallScheme, scheme_id)
    if scheme is None or scheme.wall_id != wall.id:
        raise HTTPException(404, "排版方案不存在")
    return scheme


# ---------------------------------------------------------------------- walls


class WallIn(BaseModel):
    code: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=120)
    project: str = ""
    net_width_mm: int = Field(gt=0)
    net_height_mm: int = Field(gt=0)
    board_width_mm: int = Field(default=1200, gt=0)
    board_height_mm: int = Field(default=2400, gt=0)
    grain: str = Field(default="vertical", pattern="^(vertical|horizontal|none)$")
    edge_min_mm: int = Field(gt=0)
    openings: list[dict] = []
    socket_zones: list[dict] = []


@router.post("")
async def create_wall(
    body: WallIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    exists = await db.scalar(select(Wall).where(Wall.code == body.code))
    if exists:
        raise HTTPException(409, detail={"message": f"墙面编号 {body.code} 已存在", "code": "duplicate_wall"})
    try:
        wall = await wallsvc.create_wall(db, data=body.model_dump(), user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return await wallsvc.wall_detail_dict(db, wall)


@router.get("")
async def list_walls(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    walls = (await db.scalars(select(Wall).order_by(Wall.id))).all()
    out = []
    for w in walls:
        progress = await wallsvc.wall_progress(db, w.id)
        out.append({
            "id": w.id, "code": w.code, "name": w.name, "project": w.project,
            "net_width_mm": w.net_width_mm, "net_height_mm": w.net_height_mm,
            "grain": w.grain, "edge_min_mm": w.edge_min_mm, "version": w.version,
            "status": w.status, "progress": progress,
            "scheme_count": len(w.schemes),
            "approved_scheme": next((s.label for s in w.schemes if s.status == "approved"), None),
        })
    return {"walls": out}


@router.get("/{wall_id}")
async def get_wall(wall_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    wall = await _wall_or_404(db, wall_id)
    return await wallsvc.wall_detail_dict(db, wall)


class WallPatchIn(BaseModel):
    base_version: int
    name: str | None = None
    project: str | None = None
    net_width_mm: int | None = Field(default=None, gt=0)
    net_height_mm: int | None = Field(default=None, gt=0)
    board_width_mm: int | None = Field(default=None, gt=0)
    board_height_mm: int | None = Field(default=None, gt=0)
    grain: str | None = Field(default=None, pattern="^(vertical|horizontal|none)$")
    edge_min_mm: int | None = Field(default=None, gt=0)


@router.patch("/{wall_id}")
async def update_wall(
    wall_id: int,
    body: WallPatchIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        result = await wallsvc.update_wall(
            db, wall, data=body.model_dump(exclude={"base_version"}, exclude_none=True),
            base_version=body.base_version, user=user,
        )
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


# -------------------------------------------------------------------- openings


class OpeningIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    label: str = ""
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    w: int = Field(gt=0)
    h: int = Field(gt=0)


@router.post("/{wall_id}/openings")
async def add_opening(
    wall_id: int,
    body: OpeningIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        result = await wallsvc.add_opening(db, wall, opening=body.model_dump(), user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


class OpeningPatchIn(BaseModel):
    x: int | None = Field(default=None, ge=0)
    y: int | None = Field(default=None, ge=0)
    w: int | None = Field(default=None, gt=0)
    h: int | None = Field(default=None, gt=0)
    label: str | None = None


@router.patch("/{wall_id}/openings/{opening_id}")
async def update_opening(
    wall_id: int,
    opening_id: str,
    body: OpeningPatchIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        result = await wallsvc.update_opening(
            db, wall, opening_id=opening_id, patch=body.model_dump(exclude_none=True), user=user,
        )
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


@router.delete("/{wall_id}/openings/{opening_id}")
async def delete_opening(
    wall_id: int,
    opening_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        result = await wallsvc.delete_opening(db, wall, opening_id=opening_id, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


# ----------------------------------------------------------------- socket zones


class SocketZoneIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    label: str = ""
    x: int = Field(ge=0)
    width: int = Field(gt=0)


@router.post("/{wall_id}/socket-zones")
async def add_socket_zone(
    wall_id: int,
    body: SocketZoneIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        result = await wallsvc.add_socket_zone(db, wall, zone=body.model_dump(), user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


@router.delete("/{wall_id}/socket-zones/{zone_id}")
async def delete_socket_zone(
    wall_id: int,
    zone_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        result = await wallsvc.delete_socket_zone(db, wall, zone_id=zone_id, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


# ---------------------------------------------------------------------- schemes


class SchemeIn(BaseModel):
    label: str = ""
    strategy: str = Field(pattern="^(uniform|full_board|manual)$")
    columns: list[int] | None = None


@router.post("/{wall_id}/schemes")
async def create_scheme(
    wall_id: int,
    body: SchemeIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    try:
        scheme = await wallsvc.create_scheme(
            db, wall, label=body.label, strategy=body.strategy, columns=body.columns, user=user,
        )
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return wallsvc.scheme_live_dict(wall, scheme)


class SchemePatchIn(BaseModel):
    columns: list[int] = Field(min_length=1)
    label: str | None = None


@router.patch("/{wall_id}/schemes/{scheme_id}")
async def update_scheme(
    wall_id: int,
    scheme_id: int,
    body: SchemePatchIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    scheme = await _scheme_or_404(db, wall, scheme_id)
    try:
        scheme = await wallsvc.update_scheme(db, wall, scheme, columns=body.columns, label=body.label, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return wallsvc.scheme_live_dict(wall, scheme)


@router.delete("/{wall_id}/schemes/{scheme_id}")
async def delete_scheme(
    wall_id: int,
    scheme_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("designer")),
):
    wall = await _wall_or_404(db, wall_id)
    scheme = await _scheme_or_404(db, wall, scheme_id)
    if scheme.status == "approved":
        raise HTTPException(409, detail={"message": "已批准排版不可删除", "code": "scheme_locked"})
    await db.delete(scheme)
    await db.commit()
    return {"deleted": scheme_id}


@router.get("/{wall_id}/schemes/{scheme_id}/preview")
async def scheme_preview(
    wall_id: int,
    scheme_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(current_user),
):
    wall = await _wall_or_404(db, wall_id)
    scheme = await _scheme_or_404(db, wall, scheme_id)
    return wallsvc.scheme_live_dict(wall, scheme)


@router.get("/{wall_id}/schemes/{scheme_id}/approve-preview")
async def scheme_approve_preview(
    wall_id: int,
    scheme_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(current_user),
):
    wall = await _wall_or_404(db, wall_id)
    scheme = await _scheme_or_404(db, wall, scheme_id)
    return await wallsvc.approve_preview(db, wall, scheme)


class ApproveIn(BaseModel):
    wall_version: int


@router.post("/{wall_id}/schemes/{scheme_id}/approve")
async def approve_scheme(
    wall_id: int,
    scheme_id: int,
    body: ApproveIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("installer")),
):
    wall = await _wall_or_404(db, wall_id)
    scheme = await _scheme_or_404(db, wall, scheme_id)
    try:
        result = await wallsvc.approve_scheme(db, wall, scheme, wall_version=body.wall_version, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


# ------------------------------------------------------------------ panel flow


class CutIn(BaseModel):
    measured_width_mm: int | None = Field(default=None, gt=0)
    measured_height_mm: int | None = Field(default=None, gt=0)


@panel_router.post("/{panel_id}/cut")
async def cut_panel(
    panel_id: int,
    body: CutIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("cutter")),
):
    try:
        result = await wallsvc.cut_panel(
            db, panel_id, measured_width_mm=body.measured_width_mm,
            measured_height_mm=body.measured_height_mm, user=user,
        )
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


class ScanIn(BaseModel):
    scan_code: str = Field(min_length=1)
    idempotency_key: str = ""


@panel_router.post("/issue")
async def issue_panel(
    body: ScanIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("picker")),
):
    try:
        result = await wallsvc.issue_panel(db, scan_code=body.scan_code,
                                           idempotency_key=body.idempotency_key, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


@panel_router.post("/install")
async def install_panel(
    body: ScanIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("site", "installer")),
):
    try:
        result = await wallsvc.install_panel(db, scan_code=body.scan_code,
                                             idempotency_key=body.idempotency_key, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


class MissingIn(BaseModel):
    reason: str = Field(default="现场少一块", max_length=200)


@panel_router.post("/{panel_id}/missing")
async def mark_missing(
    panel_id: int,
    body: MissingIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_roles("installer", "site")),
):
    try:
        result = await wallsvc.mark_missing(db, panel_id, reason=body.reason, user=user)
        await db.commit()
    except DomainError as exc:
        await db.rollback()
        raise _conflict(exc) from exc
    return result


# ------------------------------------------------------------------ board stock


@panel_router.get("/boards/stock")
async def list_panel_boards(db: AsyncSession = Depends(get_db), user: User = Depends(current_user)):
    boards = (await db.scalars(select(PanelBoard).order_by(PanelBoard.tag))).all()
    return {
        "summary": {
            "available": len([b for b in boards if b.status == "available"]),
            "reserved": len([b for b in boards if b.status == "reserved"]),
            "consumed": len([b for b in boards if b.status == "consumed"]),
        },
        "boards": [
            {
                "id": b.id, "tag": b.tag, "material": b.material,
                "width_mm": b.width_mm, "height_mm": b.height_mm, "grain": b.grain,
                "location": b.location, "status": b.status, "leftovers": b.leftovers,
                "note": b.note,
            }
            for b in boards
        ],
    }
