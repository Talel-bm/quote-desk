"""The hidden "true cost" rules of the fictional factory.

Real data would never show you these formulas: the ML model in forge/ has to
learn them from job history. They are rough engineering rules of thumb, tuned
to give plausible numbers, not a real transformer design method.

A config is a plain dict, e.g.
  {"product_family": "transformer", "kva": 75, "primary_v": 480, "secondary_v": "208/120",
   "phase": 3, "winding": "copper", "k_factor": 1, "enclosure": "NEMA 1",
   "efficiency": "DOE 2016"}
  {"product_family": "enclosure", "size": "24x20x8", "gauge": 14,
   "finish": "powder gray", "nema_rating": "NEMA 3R"}
"""

import numpy as np

from quote_desk.generate import families

# --- Factory constants -------------------------------------------------------
LABOR_RATE = 55.0  # US$ per labor hour at the start of the history (Nov 2023)
WAGE_INFLATION = 0.04  # labor rate rises 4% per year
OVERHEAD_RATE = 0.35  # overhead as a share of labor cost
SCRAP_FACTOR = 1.04  # 4% extra material lost to offcuts and scrap
SHEET_STEEL_RATIO = 0.42  # plain sheet steel costs ~42% of electrical steel per kg
LEARNING_EXPONENT = -0.15  # labor per unit falls as quantity rises: qty ** -0.15

# --- What makes actual cost differ from the plan (hidden from the ERP) --------
# Material spread comes from the suppliers (generate/supply.py: each supplier's price bias
# and order-to-order noise, ~6% overall); `SUPPLIER_SPREAD` is only for standalone draws.
SUPPLIER_SPREAD = 0.06
LABOR_NOISE = 0.07  # normal job-to-job labor variation
UNUSUAL_OPTION_NOISE = 0.06  # extra labor variation per rarely built option
OVERTIME_PREMIUM = 0.5  # overtime hours are paid x1.5 (the shop says how many there were)
REWORK_RATE = 0.05  # share of jobs that fail test and are partly redone
REWORK_RANGE = (1.2, 1.4)  # rework multiplies labor by this much
OVERRUN_RATE = 0.02  # share of jobs with a major problem (e.g. coil scrapped)
OVERRUN_RANGE = (1.5, 2.0)  # a major problem multiplies the whole cost

# Purchased parts sold by the unit: part number -> standard cost (US$).
HARDWARE_KITS = {"HW-S": 45.0, "HW-M": 90.0, "HW-L": 180.0, "HW-XL": 340.0}
STD_COST = dict(HARDWARE_KITS)
for _family in families.FAMILIES.values():  # each family's parts bought by the piece
    STD_COST |= getattr(_family, "PIECE_COST", {})
# Components priced off a metal index ($/kg); sheet steel follows electrical steel.
METAL_OF = {"CU-COND": "copper", "AL-COND": "aluminum", "ESTEEL": "electrical_steel",
            "BUS-CU": "copper", "BUS-AL": "aluminum"}  # fmt: skip


# --- Bill of materials and routing: one module per family -----------------------
def hardware_kit(cfg: dict) -> str:
    """The hardware kit (bolts, lugs, gaskets, labels) for a config."""
    return families.module(cfg).hardware_kit(cfg)


def materials(cfg: dict) -> dict[str, float]:
    """Material masses (kg per unit) by role, as the family defines them."""
    return families.module(cfg).materials(cfg)


def bom(cfg: dict) -> list[tuple[str, float, str]]:
    """Purchased components per unit: (part, quantity, unit), in the family's order."""
    return families.module(cfg).bom(cfg)


def routing(cfg: dict) -> list[tuple[str, float, float]]:
    """Standard operations for one unit: (operation, labor hours, machine hours)."""
    return families.module(cfg).routing(cfg)


def labor_hours(cfg: dict, qty: int) -> float:
    """Labor hours per unit, after the learning curve for a batch of `qty`."""
    standard = sum(labor for _, labor, _ in routing(cfg))
    return standard * qty**LEARNING_EXPONENT


# --- Cost ---------------------------------------------------------------------
def component_price(part: str, prices: dict[str, float], paid: dict | None = None) -> float:
    """What one kg (metals) or one piece (the rest) of a component costs.

    `paid` holds what a supplier really charged for a part; otherwise metals follow their
    index, sheet steel its usual share of electrical steel, the rest its standard cost.
    """
    if paid and part in paid:
        return paid[part]
    if part in METAL_OF:
        return prices[METAL_OF[part]]
    if part == "SHEET":
        return prices["electrical_steel"] * SHEET_STEEL_RATIO
    return STD_COST[part]


def material_cost(cfg: dict, prices: dict[str, float], paid: dict | None = None) -> float:
    """Material cost per unit (US$): metal lines plus scrap, the family's extra on the
    metal (e.g. a finish), and the parts bought by the piece."""
    metal = pieces = 0.0
    for part, qty, uom in bom(cfg):
        if uom == "kg":
            metal += qty * component_price(part, prices, paid)
        else:
            pieces += qty * component_price(part, prices, paid)
    return metal * SCRAP_FACTOR + families.module(cfg).material_extra(cfg, metal) + pieces


def labor_rate(years: float) -> float:
    """Labor rate ($/h) `years` after the start of the history, with wage inflation."""
    return LABOR_RATE * (1 + WAGE_INFLATION) ** years


def expected_unit_cost(
    cfg: dict, qty: int, prices: dict[str, float], years: float = 0.0
) -> dict[str, float]:
    """The planned cost per unit, as an estimator would compute it: materials +
    labor + overhead, with no surprises."""
    material = material_cost(cfg, prices)
    labor = labor_hours(cfg, qty) * labor_rate(years)
    overhead = labor * OVERHEAD_RATE
    return {
        "material": material,
        "labor": labor,
        "overhead": overhead,
        "total": material + labor + overhead,
    }


def unusual_options(cfg: dict) -> int:
    """How many rarely built options a config has. Rare work is less predictable."""
    return families.module(cfg).unusual_options(cfg)


def draw_effort(cfg: dict, rng: np.random.Generator, customer_factor: float = 1.0) -> dict:
    """How much work this job really takes, relative to the routing (drawn when it is won).

    The shop needs the true hours before it can schedule the job, so effort is drawn
    first and priced later: customer-specific extra work, normal variation (larger for
    rarely built options), occasional rework, and rare major overruns (which also scrap
    material).
    """
    extra = getattr(families.module(cfg), "EXTRA_LABOR_SIGMA", 0.0)  # engineered families
    sigma = LABOR_NOISE + UNUSUAL_OPTION_NOISE * unusual_options(cfg) + extra
    hours_factor = customer_factor * rng.lognormal(0, sigma)
    rework = bool(rng.random() < REWORK_RATE)
    if rework:
        hours_factor *= rng.uniform(*REWORK_RANGE)
    overrun = bool(rng.random() < OVERRUN_RATE)
    overrun_factor = float(rng.uniform(*OVERRUN_RANGE)) if overrun else 1.0
    return {
        "hours_factor": float(hours_factor * overrun_factor),
        "overrun_factor": overrun_factor,
        "rework": rework,
        "overrun": overrun,
    }


def job_unit_cost(
    cfg: dict,
    qty: int,
    prices: dict[str, float],
    years: float,
    effort: dict,
    overtime_share: float = 0.0,
    paid: dict | None = None,
) -> dict:
    """What a job really cost per unit, once it is built.

    Material at the prices its suppliers charged (`paid`, per component; the index for
    anything not in it), scrapped again on a major overrun;
    labor = planned hours x effort x the labor rate, with overtime hours paid x1.5;
    overhead as a share of labor. Nothing here is recorded in the ERP except the totals.
    """
    material = material_cost(cfg, prices, paid) * effort["overrun_factor"]
    labor = labor_hours(cfg, qty) * labor_rate(years) * effort["hours_factor"]
    labor *= 1 + OVERTIME_PREMIUM * overtime_share
    overhead = labor * OVERHEAD_RATE
    return {
        "material": material,
        "labor": labor,
        "overhead": overhead,
        "total": material + labor + overhead,
        "rework": effort["rework"],
        "overrun": effort["overrun"],
    }


def actual_unit_cost(
    cfg: dict,
    qty: int,
    prices: dict[str, float],
    rng: np.random.Generator,
    years: float = 0.0,
    overtime_share: float = 0.0,
    customer_factor: float = 1.0,
) -> dict:
    """A standalone draw of a job's actual cost, without a world around it (tests, demos).

    Same rules as the world: the supplier spread is drawn here as one lognormal on the
    index prices instead of coming from purchase orders.
    """
    spread = rng.lognormal(0, SUPPLIER_SPREAD)
    # Every component, pieces too (breakers, PLCs): Québec panels are mostly pieces
    # (audit 4c R2: their material had no spread at all).
    paid = {part: component_price(part, prices) * spread for part, _, _ in bom(cfg)}
    effort = draw_effort(cfg, rng, customer_factor)
    return job_unit_cost(cfg, qty, prices, years, effort, overtime_share, paid)
