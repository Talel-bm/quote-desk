"""Steel electrical enclosures (North plant, configure-to-order). Generator-only rules."""

import numpy as np

FAMILY = "enclosure"
FIELDS = ["size", "gauge", "finish", "nema_rating"]
SIZES = [
    "16x12x6", "20x16x8", "24x20x8", "30x24x10",
    "36x30x12", "48x36x12", "60x36x16", "72x36x18",
]  # fmt: skip
GAUGE_MM = {16: 1.52, 14: 1.90, 12: 2.66}  # sheet thickness by steel gauge
STEEL_DENSITY = 7850  # kg per cubic meter
FINISH_EXTRA = {"powder gray": 0.0, "powder white": 0.05, "galvanized": 0.15}


def sample(rng: np.random.Generator) -> dict:
    """One random, valid enclosure configuration."""
    return {
        "product_family": FAMILY,
        "size": str(rng.choice(SIZES)),
        "gauge": int(rng.choice([16, 14, 12], p=[0.3, 0.5, 0.2])),
        "finish": str(rng.choice(["powder gray", "powder white", "galvanized"], p=[0.6, 0.2, 0.2])),
        "nema_rating": str(
            rng.choice(["NEMA 1", "NEMA 3R", "NEMA 4", "NEMA 12"], p=[0.4, 0.3, 0.15, 0.15])
        ),
    }


def part_number(cfg: dict) -> str:
    """e.g. EN-24x20x8-14G-3R-GR."""
    nema = {"NEMA 1": "N1", "NEMA 3R": "3R", "NEMA 4": "N4", "NEMA 12": "N12"}[cfg["nema_rating"]]
    finish = {"powder gray": "GR", "powder white": "WH", "galvanized": "GV"}[cfg["finish"]]
    return f"EN-{cfg['size']}-{cfg['gauge']}G-{nema}-{finish}"


def description(cfg: dict) -> str:
    return f"ENCL {cfg['size']} {cfg['gauge']}GA {cfg['nema_rating']} {cfg['finish'].upper()}"


def hardware_kit(cfg: dict) -> str:
    return "HW-S" if cfg["nema_rating"] in ("NEMA 1", "NEMA 3R") else "HW-M"


def area_m2(size: str) -> float:
    """Sheet-metal surface area of a box given as 'HxWxD' in inches, plus a back panel."""
    h, w, d = (float(x) for x in size.split("x"))
    area_in2 = 2 * (h * w + h * d + w * d) + h * w  # six faces + internal back panel
    return area_in2 * 0.00064516  # square inches -> square meters


def materials(cfg: dict) -> dict[str, float]:
    """Material masses (kg per unit): just sheet steel."""
    thickness_m = GAUGE_MM[cfg["gauge"]] / 1000
    sheet_kg = area_m2(cfg["size"]) * thickness_m * STEEL_DENSITY
    return {"conductor_kg": 0.0, "core_kg": 0.0, "sheet_kg": sheet_kg}


def bom(cfg: dict) -> list[tuple[str, float, str]]:
    return [("SHEET", materials(cfg)["sheet_kg"], "kg"), (hardware_kit(cfg), 1, "ea")]


def routing(cfg: dict) -> list[tuple[str, float, float]]:
    area = area_m2(cfg["size"])
    sealed = cfg["nema_rating"] in ("NEMA 4", "NEMA 12")
    return [
        ("cut and bend", 0.4 + 0.25 * area, 0.3 + 0.2 * area),
        ("weld", (0.5 + 0.5 * area) * (1.3 if sealed else 1.0), 0.0),
        ("finish", 0.3 + 0.3 * area, 0.2 + 0.2 * area),
        ("assembly", 0.5 + (0.4 if sealed else 0.0), 0.0),
    ]


def unusual_options(cfg: dict) -> int:
    return sum([cfg["nema_rating"] == "NEMA 4", cfg["gauge"] == 12, cfg["finish"] == "galvanized"])


def material_extra(cfg: dict, metal: float) -> float:
    """Powder white and galvanizing cost a share of the metal on top."""
    return FINISH_EXTRA[cfg["finish"]] * metal
