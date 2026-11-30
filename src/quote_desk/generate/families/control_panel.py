"""Industrial control panels, UL/CSA 508A (Québec plant, engineer-to-order).

What makes them hard (SPEC 1.2): every panel is engineered for its machine, so the
engineering and wiring hours vary much more than on catalog products, and there is
little history to learn from. Components (PLC, I/O, drives, HMI) are bought by the piece.
"""

import math

import numpy as np

FAMILY = "control_panel"
FIELDS = ["io_points", "plc_size", "starters", "drives", "hmi", "panel_nema"]
EXTRA_LABOR_SIGMA = 0.30  # engineering effort varies a lot from panel to panel
PIECE_COST = {
    "PLC-MICRO": 450.0, "PLC-COMPACT": 1600.0, "PLC-MODULAR": 4800.0,
    "IO-16": 380.0,  # one 16-point I/O module
    "STR-NEMA": 210.0,  # motor starter
    "VFD-10HP": 1350.0,  # variable-frequency drive
    "HMI-7": 950.0, "HMI-15": 2600.0,
}  # fmt: skip
PLC_FOR = {16: "micro", 32: "micro", 64: "compact", 128: "compact", 256: "modular"}


def sample(rng: np.random.Generator) -> dict:
    io = int(rng.choice([16, 32, 64, 128, 256], p=[0.15, 0.25, 0.30, 0.20, 0.10]))
    plc = PLC_FOR[io] if rng.random() < 0.8 else "modular"  # some customers over-specify
    return {
        "product_family": FAMILY,
        "io_points": io,
        "plc_size": plc,
        "starters": int(rng.integers(0, 13)),
        "drives": int(rng.choice([0, 1, 2, 3, 4, 6], p=[0.3, 0.25, 0.2, 0.12, 0.08, 0.05])),
        "hmi": str(rng.choice(["none", "7 in", "15 in"], p=[0.3, 0.45, 0.25])),
        "panel_nema": str(rng.choice(["NEMA 12", "NEMA 4X"], p=[0.75, 0.25])),
    }


def part_number(cfg: dict) -> str:
    hmi = {"none": "0", "7 in": "7", "15 in": "15"}[cfg["hmi"]]
    nema = "12" if cfg["panel_nema"] == "NEMA 12" else "4X"
    return (
        f"CP-{cfg['io_points']}IO-{cfg['plc_size'][:3].upper()}-{cfg['starters']}S-"
        f"{cfg['drives']}D-H{hmi}-N{nema}"
    )


def description(cfg: dict) -> str:
    return (
        f"CTRL PNL {cfg['io_points']} I/O {cfg['plc_size'].upper()} PLC {cfg['starters']} STR "
        f"{cfg['drives']} VFD HMI {cfg['hmi'].upper()} {cfg['panel_nema']}"
    )


def hardware_kit(cfg: dict) -> str:
    return "HW-M"


def materials(cfg: dict) -> dict[str, float]:
    """Back panel and cabinet grow with the device count; a little control wire."""
    devices = cfg["io_points"] / 16 + cfg["starters"] + 2 * cfg["drives"]
    sheet_kg = (35 + 4.0 * devices) * (1.15 if cfg["panel_nema"] == "NEMA 4X" else 1.0)
    return {"wire_kg": 0.6 + 0.03 * cfg["io_points"], "sheet_kg": sheet_kg}


def bom(cfg: dict) -> list[tuple[str, float, str]]:
    m = materials(cfg)
    lines = [
        ("CU-COND", m["wire_kg"], "kg"),
        ("SHEET", m["sheet_kg"], "kg"),
        (f"PLC-{cfg['plc_size'].upper()}", 1, "ea"),
        ("IO-16", math.ceil(cfg["io_points"] / 16), "ea"),
    ]
    if cfg["starters"]:
        lines.append(("STR-NEMA", cfg["starters"], "ea"))
    if cfg["drives"]:
        lines.append(("VFD-10HP", cfg["drives"], "ea"))
    if cfg["hmi"] != "none":
        lines.append(("HMI-7" if cfg["hmi"] == "7 in" else "HMI-15", 1, "ea"))
    return lines + [(hardware_kit(cfg), 1, "ea")]


def routing(cfg: dict) -> list[tuple[str, float, float]]:
    """Engineering (drawings, PLC program) dominates small panels."""
    io = cfg["io_points"]
    return [
        (
            "engineering",
            8.0 + 0.15 * io + 2.0 * cfg["drives"] + (4.0 if cfg["hmi"] != "none" else 0),
            0.0,
        ),
        ("box fab", 2.0 + (1.5 if cfg["panel_nema"] == "NEMA 4X" else 0.0), 0.5),
        ("wiring", 0.12 * io + 1.5 * cfg["starters"] + 2.0 * cfg["drives"], 0.0),
        ("test", 2.0 + 0.02 * io + 0.5 * cfg["drives"], 0.5),
    ]


def unusual_options(cfg: dict) -> int:
    return sum([cfg["io_points"] == 256, cfg["drives"] >= 4, cfg["panel_nema"] == "NEMA 4X"])


def material_extra(cfg: dict, metal: float) -> float:
    return 0.0
