"""Panelboards (North plant, configure-to-order). Generator-only rules.

What makes them hard (SPEC 1.2): most of the cost is purchased breakers and copper bus,
so component prices and supplier slips matter more than shop hours. Rules of thumb only:
bus mass grows a little less than linearly with the amp rating, the box grows with the
number of circuits, and most circuits get a branch breaker.
"""

import numpy as np

FAMILY = "panelboard"
FIELDS = ["amps", "voltage", "phase", "circuits", "main_device", "bus_material", "mounting"]
AMPS = [100, 125, 225, 400, 600, 800]
AMPS_P = [0.15, 0.15, 0.30, 0.22, 0.10, 0.08]
VOLTAGES_3PH = ["208Y/120", "480Y/277", "600Y/347"]
# A small board cannot hold many circuits: the most circuits per amp rating.
MAX_CIRCUITS = {100: 30, 125: 42, 225: 54, 400: 66, 600: 84, 800: 84}
CIRCUITS = [18, 24, 30, 42, 54, 66, 84]
BRANCH_FILL = 0.8  # share of circuits that get a breaker; the rest are spaces
MAIN_BREAKER_COST = {100: 180.0, 125: 220.0, 225: 420.0, 400: 950.0, 600: 1650.0, 800: 2300.0}
BRANCH_COST = {"BRK-B120": 28.0, "BRK-B480": 95.0}  # one branch breaker, by voltage class
PIECE_COST = BRANCH_COST | {f"BRK-M{amps}": cost for amps, cost in MAIN_BREAKER_COST.items()}


def sample(rng: np.random.Generator) -> dict:
    """One random, valid panelboard configuration."""
    amps = int(rng.choice(AMPS, p=AMPS_P))
    phase = int(rng.choice([3, 1], p=[0.85, 0.15])) if amps <= 225 else 3
    voltage = "120/240" if phase == 1 else str(rng.choice(VOLTAGES_3PH, p=[0.55, 0.35, 0.10]))
    allowed = [c for c in CIRCUITS if c <= MAX_CIRCUITS[amps]]
    return {
        "product_family": FAMILY,
        "amps": amps,
        "voltage": voltage,
        "phase": phase,
        "circuits": int(rng.choice(allowed)),
        "main_device": str(rng.choice(["main breaker", "main lugs"], p=[0.55, 0.45])),
        "bus_material": str(rng.choice(["copper", "aluminum"], p=[0.6, 0.4])),
        "mounting": str(rng.choice(["surface", "flush"], p=[0.7, 0.3])),
    }


def part_number(cfg: dict) -> str:
    """e.g. PB-225A-208Y120-3P-42C-MB-CU-S."""
    return "-".join(
        [
            "PB",
            f"{cfg['amps']}A",
            cfg["voltage"].replace("/", ""),
            f"{cfg['phase']}P",
            f"{cfg['circuits']}C",
            "MB" if cfg["main_device"] == "main breaker" else "ML",
            "CU" if cfg["bus_material"] == "copper" else "AL",
            "S" if cfg["mounting"] == "surface" else "F",
        ]
    )


def description(cfg: dict) -> str:
    main = "MB" if cfg["main_device"] == "main breaker" else "MLO"
    bus = "CU" if cfg["bus_material"] == "copper" else "AL"
    return (
        f"PANELBD {cfg['amps']}A {cfg['voltage']} {cfg['phase']}PH {cfg['circuits']}CKT "
        f"{main} {bus} BUS {cfg['mounting'].upper()}"
    )


def hardware_kit(cfg: dict) -> str:
    return "HW-M" if cfg["amps"] <= 400 else "HW-L"


def branch_breaker(cfg: dict) -> str:
    """120/240 and 208Y/120 boards take the cheap breakers; 277 V and up the dear ones."""
    return "BRK-B120" if cfg["voltage"] in ("120/240", "208Y/120") else "BRK-B480"


def main_breaker(cfg: dict) -> str:
    return f"BRK-M{int(cfg['amps'])}"  # catalog rows hold amps as a float


def materials(cfg: dict) -> dict[str, float]:
    """Material masses (kg per unit): bus bar and the steel box.

    Copper bus ~ amps ** 0.9, longer for more circuits; aluminum needs a bigger section
    but weighs ~60% of the copper bus. The box grows with the number of circuits; a flush
    board adds a trim.
    """
    copper_kg = 0.045 * cfg["amps"] ** 0.9 * (1 + 0.5 * cfg["circuits"] / 84)
    bus_kg = copper_kg * (0.6 if cfg["bus_material"] == "aluminum" else 1.0)
    sheet_kg = 18 + 0.45 * cfg["circuits"] + (3.0 if cfg["mounting"] == "flush" else 0.0)
    return {"bus_kg": bus_kg, "sheet_kg": sheet_kg}


def bom(cfg: dict) -> list[tuple[str, float, str]]:
    m = materials(cfg)
    lines = [
        ("BUS-CU" if cfg["bus_material"] == "copper" else "BUS-AL", m["bus_kg"], "kg"),
        ("SHEET", m["sheet_kg"], "kg"),
        (branch_breaker(cfg), round(BRANCH_FILL * cfg["circuits"]), "ea"),
    ]
    if cfg["main_device"] == "main breaker":
        lines.append((main_breaker(cfg), 1, "ea"))
    return lines + [(hardware_kit(cfg), 1, "ea")]


def routing(cfg: dict) -> list[tuple[str, float, float]]:
    """Box fab, bus assembly, wiring, breaker install and test (hours for one unit)."""
    high_voltage = cfg["voltage"] in ("480Y/277", "600Y/347")
    return [
        ("box fab", 1.0 + 0.02 * cfg["circuits"], 0.5),
        ("bus assembly", 1.5 + 0.004 * cfg["amps"], 0.0),
        ("wiring", 0.08 * cfg["circuits"] * (1.2 if high_voltage else 1.0), 0.0),
        (
            "breaker install",
            0.5 + 0.05 * cfg["circuits"] + (0.8 if cfg["main_device"] == "main breaker" else 0),
            0.0,
        ),
        ("test", 0.5 + 0.002 * cfg["amps"], 0.3),
    ]


def unusual_options(cfg: dict) -> int:
    return sum([cfg["amps"] == 800, cfg["voltage"] == "600Y/347", cfg["circuits"] >= 66])


def material_extra(cfg: dict, metal: float) -> float:
    return 0.0
