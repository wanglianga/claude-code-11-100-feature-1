"""Wall cladding geometry engine (2D, millimetres, origin at wall top-left).

Geometry representation decision (brief leaves the choice to the implementer):
**axis-aligned rectangle decomposition**.  A physical panel whose openings are
cut out is stored as a set of non-overlapping rectangles ("geometry pieces").
The alternative (one orthogonal polygon with inner rings per physical board)
was rejected because rectangle sets reuse the same cut / collision / area
math everywhere.  Its known hazard — one physical panel becoming several
geometry pieces — is contained here: pieces are *never* issued their own
pick/delivery labels; labels exist only on the physical panel (see
``services/walls.py``).

Canonical subtraction of one hole from one rectangle follows the worked
example in the brief: full-height left and right strips plus the middle
top/bottom strips, e.g. a 1200x2400 board with a hole x400-800 / y800-1600
decomposes into exactly 4 rectangles totalling 2,560,000 mm².

Wall coordinate system: x grows right, y grows down, ``(0, 0)`` is the wall's
top-left corner.  Decorative seam width is already deducted from the wall's
net size, so everything here is net coverage — no seam allowance is added.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# --------------------------------------------------------------------- rects


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h

    @property
    def area(self) -> int:
        return self.w * self.h

    def intersect(self, other: "Rect") -> "Rect | None":
        x0, y0 = max(self.x, other.x), max(self.y, other.y)
        x1, y1 = min(self.x2, other.x2), min(self.y2, other.y2)
        if x0 >= x1 or y0 >= y1:
            return None
        return Rect(x0, y0, x1 - x0, y1 - y0)

    def contains(self, other: "Rect") -> bool:
        return (
            self.x <= other.x
            and self.y <= other.y
            and self.x2 >= other.x2
            and self.y2 >= other.y2
        )

    def to_dict(self) -> dict:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}


def rect_subtract(base: Rect, holes: list[Rect]) -> list[Rect]:
    """``base`` minus ``holes`` as a non-overlapping rectangle set.

    A single hole yields the canonical 4-piece decomposition (full-height
    left/right strips + middle top/bottom strips).  Several holes are applied
    sequentially, which keeps the set difference exact even when holes touch.
    """
    pieces = [base]
    for hole in holes:
        nxt: list[Rect] = []
        for p in pieces:
            hit = p.intersect(hole)
            if hit is None:
                nxt.append(p)
                continue
            # full-height left / right strips
            if hit.x > p.x:
                nxt.append(Rect(p.x, p.y, hit.x - p.x, p.h))
            if hit.x2 < p.x2:
                nxt.append(Rect(hit.x2, p.y, p.x2 - hit.x2, p.h))
            # middle top / bottom strips (between the strips above)
            if hit.y > p.y:
                nxt.append(Rect(hit.x, p.y, hit.w, hit.y - p.y))
            if hit.y2 < p.y2:
                nxt.append(Rect(hit.x, hit.y2, hit.w, p.y2 - hit.y2))
        pieces = nxt
    return [p for p in pieces if p.w > 0 and p.h > 0]


def rects_overlap(a: list[Rect], b: list[Rect]) -> Rect | None:
    for ra in a:
        for rb in b:
            hit = ra.intersect(rb)
            if hit is not None:
                return hit
    return None


# ------------------------------------------------------------------ wall spec


@dataclass(frozen=True)
class WallSpec:
    net_width_mm: int
    net_height_mm: int
    board_width_mm: int
    board_height_mm: int
    grain: str  # vertical | horizontal | none
    edge_min_mm: int

    @property
    def wall_rect(self) -> Rect:
        return Rect(0, 0, self.net_width_mm, self.net_height_mm)


@dataclass(frozen=True)
class Opening:
    id: str
    label: str
    x: int
    y: int
    w: int
    h: int

    @property
    def rect(self) -> Rect:
        return Rect(self.x, self.y, self.w, self.h)


@dataclass(frozen=True)
class SocketZone:
    """Vertical no-seam band (socket strip): no vertical seam may land in it.

    The band edges are inclusive — a seam exactly on the boundary still cuts
    the socket's clearance, so it is rejected as well.
    """

    id: str
    label: str
    x: int
    width: int

    def forbids(self, seam_x: int) -> bool:
        return self.x <= seam_x <= self.x + self.width


# ------------------------------------------------------------- column layouts


def uniform_columns(spec: WallSpec) -> list[int]:
    """Equal-width columns (均匀分缝): every column trimmed to the same width."""
    n = max(1, -(-spec.net_width_mm // spec.board_width_mm))  # ceil
    base, rem = divmod(spec.net_width_mm, n)
    # spread the remainder over the leftmost columns, widths differ by <= 1mm
    return [base + (1 if i < rem else 0) for i in range(n)]


def full_board_columns(spec: WallSpec) -> list[int]:
    """Full boards centred, symmetric edge strips (整板居中、边条对称).

    Uses as many untrimmed boards as possible while keeping both edge strips
    >= ``edge_min_mm``; the two strips differ by at most 1 mm.  For the
    worked example (5000mm wall, 1200mm boards, 400mm minimum) this yields
    ``[700, 1200, 1200, 1200, 700]`` — two trim cuts instead of five.
    """
    W, B, E = spec.net_width_mm, spec.board_width_mm, spec.edge_min_mm
    if W <= B:
        return [W]
    for k in range(W // B, -1, -1):
        rem = W - k * B
        if rem == 0:
            return [B] * k
        if rem >= 2 * E:
            left = rem // 2 + rem % 2
            right = rem // 2
            return [left] + [B] * k + [right]
    return [W]  # unreachable for sane specs; keeps the wall coverable


# ------------------------------------------------------------- layout compute


@dataclass
class PanelLayout:
    col_index: int
    rect: Rect  # gross panel rect on the wall (before openings)
    pieces: list[Rect]  # geometry pieces after subtracting this panel's holes
    hole_ids: list[str]  # openings intersecting this panel
    trim_cut: bool  # width trimmed from the stock board
    opening_cuts: int  # cut-outs made in this panel
    leftovers: list[dict]  # board-local leftover rects (trim strip + cut-outs)
    needs_site_confirm: bool

    @property
    def net_area(self) -> int:
        return sum(p.area for p in self.pieces)


@dataclass
class LayoutResult:
    columns: list[int]
    seams: list[int]
    panels: list[PanelLayout]
    violations: list[dict] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def feasible(self) -> bool:
        return not self.violations


def _violation(code: str, message: str, **extra) -> dict:
    return {"code": code, "message": message, **extra}


def validate_openings(spec: WallSpec, openings: list[Opening]) -> list[dict]:
    out: list[dict] = []
    wall = spec.wall_rect
    for o in openings:
        if o.w <= 0 or o.h <= 0:
            out.append(_violation("opening_empty", f"开口 {o.label} 尺寸必须为正数", opening=o.id))
        elif not wall.contains(o.rect):
            out.append(
                _violation(
                    "opening_out_of_wall",
                    f"开口 {o.label} 越出墙面净尺寸范围",
                    opening=o.id,
                )
            )
    for i, a in enumerate(openings):
        for b in openings[i + 1 :]:
            if a.rect.intersect(b.rect) is not None:
                out.append(
                    _violation(
                        "openings_overlap",
                        f"开口 {a.label} 与 {b.label} 相互重叠，空白面积会被重复扣除",
                        openings=[a.id, b.id],
                    )
                )
    return out


def compute_layout(
    spec: WallSpec,
    columns: list[int],
    openings: list[Opening],
    sockets: list[SocketZone],
) -> LayoutResult:
    """Compute panels, seams, cuts, leftovers and violations for one scheme.

    Pure function of (wall spec, column widths, openings, socket zones) — the
    same computation backs live editing previews, approval-time validation
    and the cut diagrams, so a dragged hole edge recomputes everywhere from
    the actual geometry.
    """
    violations: list[dict] = validate_openings(spec, openings)

    # --- columns must tile the wall exactly (no gaps, no overlaps) ---
    if not columns or any(w <= 0 for w in columns):
        violations.append(_violation("columns_invalid", "板列宽度必须为正数且至少一列"))
    elif sum(columns) != spec.net_width_mm:
        violations.append(
            _violation(
                "columns_not_covering",
                f"板列宽度合计 {sum(columns)}mm 与墙面净宽 {spec.net_width_mm}mm 不一致，存在缝隙或重叠",
                total=sum(columns),
            )
        )
    for i, w in enumerate(columns):
        if 0 < w < spec.edge_min_mm:
            violations.append(
                _violation(
                    "edge_strip_too_narrow",
                    f"第 {i + 1} 列宽 {w}mm 小于边条最小宽度 {spec.edge_min_mm}mm",
                    column=i,
                    width=w,
                )
            )
        fits_direct = w <= spec.board_width_mm and spec.net_height_mm <= spec.board_height_mm
        fits_rotated = w <= spec.board_height_mm and spec.net_height_mm <= spec.board_width_mm
        if not fits_direct and fits_rotated and spec.grain != "none":
            violations.append(
                _violation(
                    "grain_rotation",
                    f"第 {i + 1} 列宽 {w}mm 超出板宽 {spec.board_width_mm}mm，"
                    "只能横放板材才能覆盖；板材有纹理，禁止为省料旋转",
                    column=i,
                    width=w,
                )
            )
        elif not fits_direct and not fits_rotated:
            violations.append(
                _violation(
                    "panel_exceeds_board",
                    f"第 {i + 1} 列 {w}x{spec.net_height_mm}mm 超出板料 "
                    f"{spec.board_width_mm}x{spec.board_height_mm}mm 可加工范围",
                    column=i,
                    width=w,
                )
            )

    # --- seams vs socket no-seam bands ---
    seams: list[int] = []
    cursor = 0
    for w in columns[:-1]:
        cursor += w
        seams.append(cursor)
    for s in seams:
        for z in sockets:
            if z.forbids(s):
                violations.append(
                    _violation(
                        "seam_in_socket_zone",
                        f"缝线 {s}mm 落入插座禁缝区 {z.label}（{z.x}–{z.x + z.width}mm）",
                        seam=s,
                        zone=z.id,
                    )
                )

    # --- per-panel geometry: each physical panel subtracts only its own ---
    # hole portions; a hole spanning columns is subtracted once per panel,
    # never twice from the whole wall.
    panels: list[PanelLayout] = []
    x = 0
    for idx, w in enumerate(columns):
        rect = Rect(x, 0, w, spec.net_height_mm)
        holes = [o for o in openings if rect.intersect(o.rect) is not None]
        pieces = rect_subtract(rect, [o.rect for o in holes])
        trim = w < spec.board_width_mm
        leftovers: list[dict] = []
        if trim:
            leftovers.append(
                {
                    "kind": "trim_strip",
                    "x": w,
                    "y": 0,
                    "w": spec.board_width_mm - w,
                    "h": spec.board_height_mm,
                }
            )
        for o in holes:
            hit = rect.intersect(o.rect)
            assert hit is not None
            leftovers.append(
                {
                    "kind": "opening_cutout",
                    "opening": o.id,
                    "x": hit.x - x,  # board-local
                    "y": hit.y,
                    "w": hit.w,
                    "h": hit.h,
                }
            )
        touches_socket = any(z.x < rect.x2 and z.x + z.width > rect.x for z in sockets)
        panels.append(
            PanelLayout(
                col_index=idx,
                rect=rect,
                pieces=pieces,
                hole_ids=[o.id for o in holes],
                trim_cut=trim,
                opening_cuts=len(holes),
                leftovers=leftovers,
                needs_site_confirm=bool(holes) or touches_socket,
            )
        )
        x += w

    # --- cross-panel overlap check (geometry pieces must never overlap) ---
    for i in range(len(panels)):
        for j in range(i + 1, len(panels)):
            hit = rects_overlap(panels[i].pieces, panels[j].pieces)
            if hit is not None:
                violations.append(
                    _violation(
                        "pieces_overlap",
                        f"第 {i + 1} 列与第 {j + 1} 列几何片在 ({hit.x},{hit.y}) 处重叠",
                        columns=[i, j],
                    )
                )

    gross = spec.wall_rect.area
    opening_area = sum(o.rect.area for o in openings)
    net = sum(p.net_area for p in panels)
    trim_cuts = sum(1 for p in panels if p.trim_cut)
    opening_cuts = sum(p.opening_cuts for p in panels)
    metrics = {
        "physical_boards": len(panels),
        "geometry_pieces": sum(len(p.pieces) for p in panels),
        "gross_area_mm2": gross,
        "opening_area_mm2": opening_area,
        "net_area_mm2": net,
        # no overlap + full cover => net == gross - openings (never double counted)
        "area_balanced": net == gross - opening_area,
        "overlap_free": not any(v["code"] == "pieces_overlap" for v in violations),
        "trim_cuts": trim_cuts,
        "opening_cuts": opening_cuts,
        "total_cuts": trim_cuts + opening_cuts,
        "site_confirm_positions": [p.col_index for p in panels if p.needs_site_confirm],
        "leftovers": [
            {"column": p.col_index, **lo} for p in panels for lo in p.leftovers
        ],
    }
    return LayoutResult(columns=list(columns), seams=seams, panels=panels,
                        violations=violations, metrics=metrics)


def panel_signature(rect: Rect, pieces: list[Rect]) -> tuple:
    """Geometry identity used to re-match cut panels after a wall revision.

    Two positions are interchangeable for an already-cut panel only when both
    the gross rect and the hole-subtracted pieces are identical.
    """
    return (rect.x, rect.y, rect.w, rect.h, tuple(sorted((p.x, p.y, p.w, p.h) for p in pieces)))
