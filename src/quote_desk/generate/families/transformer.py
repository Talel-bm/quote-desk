"""Dry-type transformers (North plant, configure-to-order). Generator-only rules.

Every family module has the same parts: FIELDS, `sample`, `part_number`, `description`,
`materials`, `bom`, `routing`, `unusual_options`, `material_extra`.
"""

import numpy as np

FAMILY = "transformer"
FIELDS = ["kva", "primary_v", "secondary_v", "phase", "winding", "k_factor", "enclosure",
          "efficiency"]  # fmt: skip
KVA_3PH = [15, 30, 45, 75, 112.5, 150, 225, 300, 500, 750, 1000]
KVA_1PH = [15, 25, 37.5, 50, 75, 100]
SECONDARY_BY_PRIMARY = {
    480: ["208/120"],
    600: ["208/120", "480/277"],
    4160: ["208/120", "480/277", "600/347"],
}


def sample(rng: np.random.Generator) -> dict:
    """One random, valid transformer configuration."""
    phase = int(rng.choice([3, 1], p=[0.8, 0.2]))
    primary = int(rng.choice([480, 600, 4160], p=[0.5, 0.35, 0.15]))
    return {
        "product_family": FAMILY,
        "kva": float(rng.choice(KVA_3PH if phase == 3 else KVA_1PH)),
        "primary_v": primary,
        "secondary_v": str(rng.choice(SECONDARY_BY_PRIMARY[primary])),
        "phase": phase,
        "winding": str(rng.choice(["copper", "aluminum"], p=[0.45, 0.55])),
        "k_factor": int(rng.choice([1, 4, 13], p=[0.7, 0.2, 0.1])),
        "enclosure": str(rng.choice(["NEMA 1", "NEMA 3R"], p=[0.75, 0.25])),
        "efficiency": str(rng.choice(["DOE 2016", "premium"], p=[0.7, 0.3])),
    }


def part_number(cfg: dict) -> str:
    """Systematic part number, e.g. TX-75-3P-480-208120-CU-K1-N1-D."""
    return "-".join(
        [
            "TX",
            f"{cfg['kva']:g}",
            f"{cfg['phase']}P",
            str(cfg["primary_v"]),
            cfg["secondary_v"].replace("/", ""),
            "CU" if cfg["winding"] == "copper" else "AL",
            f"K{cfg['k_factor']}",
            "N1" if cfg["enclosure"] == "NEMA 1" else "3R",
            "D" if cfg["efficiency"] == "DOE 2016" else "P",
        ]
    )


def description(cfg: dict) -> str:
    return (
        f"XFMR {cfg['kva']:g}KVA {cfg['phase']}PH {cfg['primary_v']}-{cfg['secondary_v']} "
        f"{'CU' if cfg['winding'] == 'copper' else 'AL'} K{cfg['k_factor']} "
        f"{cfg['enclosure']} {cfg['efficiency'].upper()}"
    )


def hardware_kit(cfg: dict) -> str:
    """Bolts, lugs, gaskets, labels: the kit grows with kVA."""
    kva = cfg["kva"]
    if kva <= 45:
        return "HW-S"
    if kva <= 150:
        return "HW-M"
    if kva <= 500:
        return "HW-L"
    return "HW-XL"


def materials(cfg: dict) -> dict[str, float]:
    """Material masses (kg per unit).

    Core and winding mass grow like kVA ** 0.75 (bigger units are more material-efficient
    per kVA). Aluminum conducts worse than copper, so it needs a bigger cross-section,
    but it is so much lighter that the winding weighs about half as much.
    """
    size = cfg["kva"] ** 0.75
    k_core = {1: 1.00, 4: 1.05, 13: 1.15}[cfg["k_factor"]]
    k_wind = {1: 1.00, 4: 1.10, 13: 1.25}[cfg["k_factor"]]
    premium = cfg["efficiency"] == "premium"
    single_phase = cfg["phase"] == 1

    core_kg = 6.3 * size * k_core * (1.12 if premium else 1.0) * (0.85 if single_phase else 1.0)
    copper_equiv_kg = 2.0 * size * k_wind * (1.08 if premium else 1.0)
    if cfg["primary_v"] == 4160:
        copper_equiv_kg *= 1.15  # medium-voltage primary needs more insulation and turns
    conductor_kg = copper_equiv_kg * (0.5 if cfg["winding"] == "aluminum" else 1.0)
    sheet_kg = 4.5 * cfg["kva"] ** 0.6 * (1.2 if cfg["enclosure"] == "NEMA 3R" else 1.0)
    return {"conductor_kg": conductor_kg, "core_kg": core_kg, "sheet_kg": sheet_kg}


def bom(cfg: dict) -> list[tuple[str, float, str]]:
    """Purchased components per unit: (part, quantity, unit)."""
    m = materials(cfg)
    conductor = "CU-COND" if cfg["winding"] == "copper" else "AL-COND"
    return [
        (conductor, m["conductor_kg"], "kg"),
        ("ESTEEL", m["core_kg"], "kg"),
        ("SHEET", m["sheet_kg"], "kg"),
        (hardware_kit(cfg), 1, "ea"),
    ]


def routing(cfg: dict) -> list[tuple[str, float, float]]:
    """Standard operations for one unit: (operation, labor hours, machine hours)."""
    s = cfg["kva"] ** 0.6
    k_extra = {1: 1.0, 4: 1.1, 13: 1.25}[cfg["k_factor"]]
    return [
        ("coil winding", 0.60 * s * k_extra, 0.45 * s),
        ("core stacking", 0.35 * s, 0.10 * s),
        ("assembly", 3.0 + 0.03 * cfg["kva"], 0.0),
        ("test", 1.5 + 0.004 * cfg["kva"], 1.0),
        ("enclosure and paint", 1.5 + 0.02 * cfg["kva"], 0.5),
    ]


def unusual_options(cfg: dict) -> int:
    """Rarely built options: rare work is less predictable."""
    return sum([cfg["k_factor"] == 13, cfg["primary_v"] == 4160, cfg["efficiency"] == "premium"])


def material_extra(cfg: dict, metal: float) -> float:
    return 0.0
