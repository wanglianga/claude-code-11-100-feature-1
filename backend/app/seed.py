"""Fictional inventory + demo accounts. Safe to run repeatedly."""
from __future__ import annotations

from sqlalchemy import select

from .db import SessionLocal
from .models import (
    Bar,
    BarStatus,
    PanelBoard,
    PanelBoardStatus,
    User,
    Wall,
    WallScheme,
)
from .security import hash_password

DEMO_USERS = [
    ("planner", "项目负责人·李工", "planner", "planner123"),
    ("picker", "领料员·王师傅", "picker", "picker123"),
    ("picker2", "领料员·赵师傅", "picker", "picker123"),
    ("cutter", "锯切员·陈师傅", "cutter", "cutter123"),
    ("inspector", "余料验收员·周工", "inspector", "inspector123"),
    ("designer", "墙面设计员·林工", "designer", "designer123"),
    ("installer", "安装负责人·赵工", "installer", "installer123"),
    ("site", "现场安装员·小孙", "site", "site123"),
]

# tag, material, grade, nominal, measured, defect zones, location, note
DEMO_BARS = [
    # The worked example from the brief: 6000 x2 + 4000 x1, all grade A
    ("Y-A-6000-01", "Q235方钢", "A", 6000, 6000, [], "A-01-01", "同等级库存，例题原材"),
    ("Y-A-6000-02", "Q235方钢", "A", 6000, 6000, [], "A-01-02", "同等级库存，例题原材"),
    ("Y-A-4000-01", "Q235方钢", "A", 4000, 4000, [], "A-01-03", "同等级库存，例题原材"),
    # Extra stock for other scenarios
    ("Y-A-6000-03", "Q235方钢", "A", 6000, 5988, [], "A-01-04", "实测比标称短 12mm"),
    (
        "Y-A-6000-04",
        "Q235方钢",
        "A",
        6000,
        6000,
        [{"start_mm": 2490, "end_mm": 2690, "reason": "结疤锈蚀"}],
        "A-02-01",
        "禁切区 2490-2690mm，成品不得跨越",
    ),
    (
        "Y-A-8000-01",
        "Q235方钢",
        "A",
        8000,
        8000,
        [{"start_mm": 3980, "end_mm": 4080, "reason": "夹渣"}],
        "A-02-02",
        "禁切区 3980-4080mm",
    ),
    ("Y-B-6000-01", "Q235方钢", "B", 6000, 6000, [], "B-01-01", "降低等级，可替代 A 用于非受力件"),
    ("Y-B-5000-01", "Q235方钢", "B", 5000, 4990, [], "B-01-02", "实测 4990mm"),
    ("Y-C-6000-01", "Q235方钢", "C", 6000, 6000, [], "C-01-01", "最低等级"),
    ("Y-A-3000-01", "Q235方钢", "A", 3000, 3000, [], "A-01-05", "短料"),
    # Different material must not be mixed into a Q235 plan
    ("Y-A-6061-01", "6061铝管", "A", 6000, 6000, [], "L-01-01", "其他材质，排料不得混用"),
]

# 再生饰面板库存（虚构）：1200x2400、纹理竖向
DEMO_PANEL_BOARDS = [
    (f"PB-1200x2400-{i:02d}", "再生木饰面板", 1200, 2400, "vertical", f"B-01-{i:02d}", "例题板料")
    for i in range(1, 11)
] + [
    ("PB-NOGRAIN-01", "再生素面板", 1200, 2400, "none", "B-02-01", "无纹理板，仅可用于无纹理墙面"),
    ("PB-NOGRAIN-02", "再生素面板", 1200, 2400, "none", "B-02-02", "无纹理板，仅可用于无纹理墙面"),
]

# 演示墙面（题目算例）：净 5000x2400，边条 >=400，纹理竖向
DEMO_WALL = {
    "code": "W-101",
    "name": "样板间西墙",
    "project": "滨江样板间",
    "net_width_mm": 5000,
    "net_height_mm": 2400,
    "board_width_mm": 1200,
    "board_height_mm": 2400,
    "grain": "vertical",
    "edge_min_mm": 400,
    # 窗洞横跨整板方案的第 2/3/4 列，用于演示跨列开口各自求差
    "openings": [
        {"id": "O1", "label": "窗洞", "x": 1700, "y": 700, "w": 1500, "h": 1000},
    ],
    # 插座禁缝区留空：演示流程中随后在横向 2000mm 处加入宽 100mm 的禁缝区
    "socket_zones": [],
}


async def seed_if_empty() -> None:
    async with SessionLocal() as db:
        users = (await db.scalars(select(User))).all()
        if not users:
            for username, display, role, pwd in DEMO_USERS:
                db.add(
                    User(
                        username=username,
                        display_name=display,
                        role=role,
                        password_hash=hash_password(pwd),
                    )
                )
        existing_tags = set((await db.scalars(select(Bar.tag))).all())
        for tag, material, grade, nominal, measured, zones, loc, note in DEMO_BARS:
            if tag in existing_tags:
                continue
            db.add(
                Bar(
                    tag=tag,
                    material=material,
                    grade=grade,
                    nominal_length_mm=nominal,
                    measured_length_mm=measured,
                    defect_zones=zones,
                    location=loc,
                    status=BarStatus.AVAILABLE,
                    note=note,
                )
            )
        existing_boards = set((await db.scalars(select(PanelBoard.tag))).all())
        for tag, material, w, h, grain, loc, note in DEMO_PANEL_BOARDS:
            if tag in existing_boards:
                continue
            db.add(
                PanelBoard(
                    tag=tag,
                    material=material,
                    width_mm=w,
                    height_mm=h,
                    grain=grain,
                    location=loc,
                    status=PanelBoardStatus.AVAILABLE,
                    note=note,
                )
            )
        wall = await db.scalar(select(Wall).where(Wall.code == DEMO_WALL["code"]))
        if wall is None:
            wall = Wall(**DEMO_WALL, version=1)
            db.add(wall)
            await db.flush()
            db.add_all(
                [
                    WallScheme(
                        wall_id=wall.id,
                        label="方案A · 均匀分缝（5×1000）",
                        strategy="uniform",
                        columns=[1000, 1000, 1000, 1000, 1000],
                        wall_version=1,
                    ),
                    WallScheme(
                        wall_id=wall.id,
                        label="方案B · 整板居中对称边条（700/1200×3/700）",
                        strategy="full_board",
                        columns=[700, 1200, 1200, 1200, 700],
                        wall_version=1,
                    ),
                ]
            )
        await db.commit()


if __name__ == "__main__":
    asyncio_run = __import__("asyncio").run
    asyncio_run(seed_if_empty())
    print("seed done")
