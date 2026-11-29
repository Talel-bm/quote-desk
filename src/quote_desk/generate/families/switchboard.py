"""Switchboards (Québec plant, configure/engineer-to-order). Generator-only rules.

What makes them hard (SPEC 1.2): few, large, varied jobs. Most cost is copper bus, the
main device and feeder breakers; every extra section adds steel, bus and wiring.
"""

import numpy as np

FAMILY = "switchboard"
FIELDS = ["sb_amps", "sections", "bus_material", "sb_main", "metering", "kaic"]
AMPS = [800, 1200, 1600, 2000, 2500, 3000, 4000]
AMPS_P = [0.20, 0.22, 0.20, 0.15, 0.10, 0.08, 0.05]
EXTRA_LABOR_SIGMA = 0.10  # varied jobs: more hidden labor variation than a catalog item
PIECE_COST = {
    **{f"SBM-{a}": 2500.0 + 2.2 * a for a in AMPS},  # main breaker or switch, by rating
    "SBF-400": 1400.0,  # one feeder breaker
    "MTR-UTIL": 650.0,  # utility metering compartment
    "MTR-DIG": 2200.0,  # digital power meter with CTs
}


def sample(rng: np.random.Generator) -> dict:
    amps = int(rng.choice(AMPS, p=AMPS_P))
    low = 1 if amps <= 1200 else 2
    return {
        "product_family": FAMILY,
        "sb_amps": amps,
        "sections": int(rng.integers(low, low + 4)),
        "bus_material": str(rng.choice(["copper", "aluminum"], p=[0.7, 0.3])),
        "sb_main": str(
            rng.choice(["main breaker", "main switch", "main lugs"], p=[0.6, 0.25, 0.15])
        ),
        "metering": str(rng.choice(["none", "utility", "digital"], p=[0.4, 0.35, 0.25])),
        "kaic": int(rng.choice([42, 65, 100], p=[0.5, 0.35, 0.15])),
    }


def part_number(cfg: dict) -> str:
    main = {"main breaker": "MB", "main switch": "MS", "main lugs": "ML"}[cfg["sb_main"]]
    meter = {"none": "N", "utility": "U", "digital": "D"}[cfg["metering"]]
    bus = "CU" if cfg["bus_material"] == "copper" else "AL"
    return f"SB-{cfg['sb_amps']}A-{cfg['sections']}S-{bus}-{main}-{meter}-{cfg['kaic']}K"


def description(cfg: dict) -> str:
    return (
        f"SWBD {cfg['sb_amps']}A {cfg['sections']} SECT {cfg['bus_material'].upper()} BUS "
        f"{cfg['sb_main'].upper()} METER {cfg['metering'].upper()} {cfg['kaic']}KAIC"
    )


def hardware_kit(cfg: dict) -> str:
    return "HW-XL"


def feeders(cfg: dict) -> int:
    """Feeder breakers: about four per section after the main section."""
    return 4 * cfg["sections"] - (2 if cfg["sb_main"] != "main lugs" else 0)


def materials(cfg: dict) -> dict[str, float]:
    """Bus ~ amps ** 0.9 per section; each section is a ~140 kg steel cabinet."""
    copper_kg = 0.16 * cfg["sb_amps"] ** 0.9 * (0.6 + 0.4 * cfg["sections"])
    bus_kg = copper_kg * (0.6 if cfg["bus_material"] == "aluminum" else 1.0)
    return {"bus_kg": bus_kg, "sheet_kg": 140.0 * cfg["sections"]}


def bom(cfg: dict) -> list[tuple[str, float, str]]:
    m = materials(cfg)
    lines = [
        ("BUS-CU" if cfg["bus_material"] == "copper" else "BUS-AL", m["bus_kg"], "kg"),
        ("SHEET", m["sheet_kg"], "kg"),
        ("SBF-400", feeders(cfg), "ea"),
    ]
    if cfg["sb_main"] != "main lugs":
        lines.append((f"SBM-{int(cfg['sb_amps'])}", 1, "ea"))
    if cfg["metering"] != "none":
        lines.append(("MTR-UTIL" if cfg["metering"] == "utility" else "MTR-DIG", 1, "ea"))
    return lines + [(hardware_kit(cfg), 1, "ea")]


def routing(cfg: dict) -> list[tuple[str, float, float]]:
    s, a = cfg["sections"], cfg["sb_amps"]
    return [
        ("box fab", 6.0 * s, 2.0 * s),
        ("bus assembly", 4.0 + 0.006 * a * s**0.5, 0.0),
        ("wiring", 5.0 * s + (6.0 if cfg["metering"] == "digital" else 0.0), 0.0),
        ("breaker install", 1.5 * feeders(cfg) + 3.0, 0.0),
        ("test", 4.0 + 1.5 * s + (2.0 if cfg["kaic"] == 100 else 0.0), 2.0),
    ]


def unusual_options(cfg: dict) -> int:
    return sum([cfg["sb_amps"] >= 3000, cfg["kaic"] == 100, cfg["sections"] >= 5])


def material_extra(cfg: dict, metal: float) -> float:
    return 0.0
