"""Build the synthetic ERP database for Lakeshore Electric (fictional).

`build_erp()` returns every table as a pandas DataFrame; `generate()` writes
them to data/generated/erp.sqlite. Same seed -> same database.
"""

import heapq
import sqlite3
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

from quote_desk import config
from quote_desk.generate import commodity, families, shop, supply
from quote_desk.generate import cost_model as cm

HISTORY_START = pd.Timestamp("2023-11-01")
HISTORY_END = pd.Timestamp("2026-10-31")
TODAY = pd.Timestamp("2026-11-20")
N_JOBS = 3600  # quotes in the North history (Step 4c: +600 so panelboards add ~20%)

# --- Product options ---------------------------------------------------------
FAMILY_TARGETS = {"transformer": 300, "enclosure": 100, "panelboard": 150}  # catalog sizes
TRANSFORMER_FIELDS = families.transformer.FIELDS
ENCLOSURE_FIELDS = families.enclosure.FIELDS

# --- Customers ----------------------------------------------------------------
SEGMENTS = ["contractor", "distributor", "OEM", "utility"]
SEGMENT_SHARE = [0.35, 0.25, 0.25, 0.15]
# List markups on the estimated cost. Calibrated (Step 6a) so the history looks like a
# real plant: hit rates ~34-53% and most won jobs profitable, given the hidden costs the
# estimators never see. The estimator habits (ADR 0015) were not changed to get there.
SEGMENT_MARGIN = {"contractor": 0.40, "distributor": 0.30, "OEM": 0.34, "utility": 0.32}
SEGMENT_TRANSFORMER_SHARE = {"contractor": 0.7, "distributor": 0.6, "OEM": 0.3, "utility": 0.95}
# Panelboards are first chosen with this share; the rest split transformer / enclosure as
# before. ~20% of quotes overall at the segment mix (contractors buy the most).
SEGMENT_PANELBOARD_SHARE = {"contractor": 0.30, "distributor": 0.25, "OEM": 0.10, "utility": 0.05}

ROUTINE_NOTES = [
    "rush - customer needs by month end",
    "cust supplied drawing rev B",
    "match previous order",
    "partial shipment ok",
    "per phone call w/ buyer",
    "credit hold released",
    "label per customer spec",
]


# --- Helpers ------------------------------------------------------------------
def iso(date) -> str:
    """Format a date as 'YYYY-MM-DD' for storage in SQLite."""
    return pd.Timestamp(date).strftime("%Y-%m-%d")


def popularity(n: int, rng: np.random.Generator) -> np.ndarray:
    """Random 'Zipf-like' weights: a few items are ordered a lot, most rarely."""
    weights = 1.0 / np.arange(1, n + 1) ** 1.1
    rng.shuffle(weights)
    return weights / weights.sum()


# --- Customers ----------------------------------------------------------------
def make_customers(rng: np.random.Generator, fake: Faker, n: int = 60) -> pd.DataFrame:
    """Fictional customers with a segment, region, email domain and order volume."""
    rows = []
    for i in range(n):
        name = fake.unique.company()
        words = ["".join(ch for ch in w if ch.isalnum()) for w in name.lower().split()]
        domain = "".join(words[:2]) + ".com"  # "Garza Inc" -> garzainc.com
        first, last = fake.first_name(), fake.last_name()
        contact = f"{first} {last}"
        segment = rng.choice(SEGMENTS, p=SEGMENT_SHARE)
        country = rng.choice(["US", "CA"], p=[0.7, 0.3])
        region = fake.state_abbr() if country == "US" else rng.choice(["ON", "QC", "AB", "BC"])
        rows.append(
            {
                "customer_id": f"C{1001 + i}",
                "name": name,
                "segment": str(segment),
                "country": str(country),
                "region": str(region),
                "email_domain": domain,
                "contact_name": contact,
                "contact_email": f"{first.lower()}.{last.lower()}@{domain}",
                "payment_terms": str(rng.choice(["Net 30", "Net 45", "Net 60"])),
                # Hidden helpers for job generation, dropped before saving.
                "_volume": rng.lognormal(0, 1),
                "_p_transformer": SEGMENT_TRANSFORMER_SHARE[segment],
                "_p_panelboard": SEGMENT_PANELBOARD_SHARE[segment],
                # Some customers always need extra work (special labels, witnessed
                # tests, paperwork). Nobody records it; it only shows in their costs.
                "_labor_factor": rng.lognormal(0, 0.10),
            }
        )
    return pd.DataFrame(rows)


# --- Catalog ------------------------------------------------------------------
def part_number(cfg: dict) -> str:
    """Systematic part number from the family's rule, e.g. TX-75-3P-480-208120-CU-K1-N1-D."""
    return families.module(cfg).part_number(cfg)


def description(cfg: dict) -> str:
    """Human-readable item description, the way an ERP catalog shows it."""
    return families.module(cfg).description(cfg)


def make_catalog(rng: np.random.Generator, targets: dict | None = None) -> pd.DataFrame:
    """Finished-goods catalog: unique configurations per family, families in a fixed order
    (adding a family at the end leaves the earlier families' items unchanged)."""
    configs: dict[str, dict] = {}
    for family, target in (targets or FAMILY_TARGETS).items():
        found = 0
        while found < target:
            cfg = families.FAMILIES[family].sample(rng)
            pn = part_number(cfg)
            if pn not in configs:
                configs[pn] = cfg
                found += 1
    rows = [
        {"part_number": pn, "item_type": "finished", "description": description(cfg)} | cfg
        for pn, cfg in configs.items()
    ]
    return pd.DataFrame(rows)


METAL_COMPONENTS = [
    ("CU-COND", "Copper magnet wire"),
    ("AL-COND", "Aluminum magnet strip"),
    ("ESTEEL", "Electrical steel, grain oriented"),
    ("SHEET", "Sheet steel, cold rolled"),
    ("BUS-CU", "Copper bus bar"),
    ("BUS-AL", "Aluminum bus bar"),
]


def component_name(part: str) -> str:
    """How the item master describes a part bought by the piece."""
    if part.startswith("HW-"):
        return f"Hardware kit {part[3:]}"
    if part.startswith("BRK-M"):
        return f"Main breaker {part[5:]}A"
    if part.startswith("BRK-B"):
        return f"Branch breaker {part[5:]}V class"
    return part


def make_components(catalog: pd.DataFrame) -> pd.DataFrame:
    """Purchased raw materials and parts: exactly what the catalog's BOMs use, metals first."""
    used = {part for _, item in catalog.iterrows() for part, _, _ in cm.bom(item_config(item))}
    rows = [(pn, desc, "kg", None) for pn, desc in METAL_COMPONENTS if pn in used] + [
        (pn, component_name(pn), "ea", cost) for pn, cost in cm.STD_COST.items() if pn in used
    ]
    return pd.DataFrame(
        [
            {
                "part_number": pn,
                "item_type": "component",
                "description": desc,
                "uom": uom,
                "std_cost": cost,
            }
            for pn, desc, uom, cost in rows
        ]
    )


def item_config(item: pd.Series) -> dict:
    """Read a config dict back out of a catalog row."""
    cfg = {"product_family": item["product_family"]}
    for field in families.FAMILIES[item["product_family"]].FIELDS:
        value = item[field]
        cfg[field] = value.item() if hasattr(value, "item") else value
    return cfg


# --- BOMs and routings --------------------------------------------------------
def make_boms(catalog: pd.DataFrame) -> pd.DataFrame:
    """Material lines per finished item, all in kg (the mess step converts some to lb)."""
    rows = []
    for _, item in catalog.iterrows():
        for n, (component, qty, uom) in enumerate(cm.bom(item_config(item)), start=1):
            rows.append(
                {
                    "parent_part": item["part_number"],
                    "line_no": n,
                    "component_part": component,
                    "qty": round(float(qty), 2),
                    "uom": uom,
                }
            )
    return pd.DataFrame(rows)


def make_routings(catalog: pd.DataFrame) -> pd.DataFrame:
    """Standard operations per finished item (hours for one unit)."""
    rows = []
    for _, item in catalog.iterrows():
        for n, (op, labor, machine) in enumerate(cm.routing(item_config(item)), start=1):
            rows.append(
                {
                    "part_number": item["part_number"],
                    "op_seq": n * 10,
                    "operation": op,
                    "work_center": shop.OPERATION_WC[op],
                    "labor_hours": round(labor, 2),
                    "machine_hours": round(machine, 2),
                }
            )
    return pd.DataFrame(rows)


# --- Jobs (quote history) -----------------------------------------------------
def pick_quantity(rng: np.random.Generator, family: str) -> int:
    """Order quantity: mostly small, sometimes large."""
    if family == "transformer":
        return int(rng.choice([1, 2, 3, 4, 5, 6, 8, 10, 12, 20], p=[
            0.35, 0.18, 0.12, 0.08, 0.08, 0.05, 0.05, 0.04, 0.03, 0.02,
        ]))  # fmt: skip
    if family == "panelboard":
        return int(rng.choice([1, 2, 3, 4, 6, 8, 12], p=[0.30, 0.20, 0.15, 0.12, 0.10, 0.08, 0.05]))
    return int(rng.choice([1, 2, 5, 10, 20, 25, 50], p=[0.2, 0.2, 0.2, 0.15, 0.1, 0.1, 0.05]))


# --- The estimators (ADR 0015, fixed before any re-measurement) ----------------
N_ESTIMATORS = 4
ESTIMATOR_BIAS_SIGMA = 0.05  # each estimator's personal bias (lognormal sigma)
ANCHOR_WEIGHT = 0.5  # how much the last quote for the same part pulls the estimate
QTY_BRACKET, QTY_DISCOUNT = 10, 0.05  # their only nod to quantity: 5% off from 10 units
RARE_UNDERESTIMATE = (0.10, 0.25)  # labor of rarely built options is underestimated
NOISE_CALM, NOISE_BUSY = 0.06, 0.12  # estimate noise grows when the shop is busy


def quarter_start(date: pd.Timestamp) -> pd.Timestamp:
    """First day of the date's quarter: estimators refresh metal prices quarterly."""
    return pd.Timestamp(year=date.year, month=3 * ((date.month - 1) // 3) + 1, day=1)


def estimator_cost(cfg, qty, quote_date, prices, rng, bias=1.0, workload=1.0, anchor=None):
    """The unit cost an estimator believes, from human habits rather than the true plan.

    1. Metal prices from the start of the quarter (refreshed quarterly).
    2. No learning curve: a single unit's cost, minus 5% from 10 units.
    3. Labor of rarely built options underestimated by 10-25%.
    4. Anchored: half on the last estimate for the same part, if there is one.
    5. A personal bias per estimator, and noise that grows with the shop's workload.
    """
    stale = commodity.prices_on(prices, max(quarter_start(quote_date), HISTORY_START))
    plan = cm.expected_unit_cost(cfg, 1, stale, years_since_start(quote_date))
    labor = plan["labor"] + plan["overhead"]
    if cm.unusual_options(cfg):
        labor *= 1 - rng.uniform(*RARE_UNDERESTIMATE)
    cost = plan["material"] + labor
    if qty >= QTY_BRACKET:
        cost *= 1 - QTY_DISCOUNT
    if anchor is not None:
        cost = (1 - ANCHOR_WEIGHT) * cost + ANCHOR_WEIGHT * anchor
    busy = float(np.clip((workload - 0.9) / 0.3, 0, 1))
    sigma = NOISE_CALM + (NOISE_BUSY - NOISE_CALM) * busy
    return cost * bias * rng.lognormal(0, sigma)


def estimator_quote(cfg, qty, quote_date, segment, prices, rng, **habits) -> tuple[float, float]:
    """What the estimator quoted, and the estimated unit cost behind it."""
    est_cost = estimator_cost(cfg, qty, quote_date, prices, rng, **habits)
    margin = SEGMENT_MARGIN[segment] + rng.normal(0, 0.03)
    return round(est_cost * (1 + margin), 2), round(est_cost, 2)


# --- Winning against a competitor ------------------------------------------------
MARKET_MARGIN = 0.34  # a competitor's typical markup on the true planned cost
COMPETITOR_SPREAD = 0.10  # how much competitors' prices scatter (lognormal sigma)
PRICE_SENSITIVITY = 10.0  # how fast the chance of winning falls as we price above them
BASE_PREFERENCE = -0.3  # at equal price, a slight preference for the incumbent supplier


def win_probability(quoted_price: float, competitor_price: float) -> float:
    """Chance of winning against one competitor's price (logistic in the price ratio)."""
    gap = np.log(quoted_price / competitor_price)
    return float(1 / (1 + np.exp(BASE_PREFERENCE + PRICE_SENSITIVITY * gap)))


def competitor_price(true_cost: float, rng: np.random.Generator) -> float:
    return true_cost * (1 + MARKET_MARGIN) * rng.lognormal(0, COMPETITOR_SPREAD)


def years_since_start(date) -> float:
    """Years between the start of the history and `date` (drives wage inflation)."""
    return (pd.Timestamp(date) - HISTORY_START).days / 365.25


# --- Orders: buying parts and building in the shop (Step 4b) --------------------
ORDER_LAG_DAYS = (3, 15)  # a won quote becomes an order 3-14 days later
# The planners' standard promise to the customer, whatever the backlog (what a lead-time
# model will have to beat in Step 6b).
PROMISED_LEAD_DAYS = {"transformer": 56, "enclosure": 28, "panelboard": 42}


@dataclass
class Order:
    """A won job on its way through purchasing and the shop (generator state)."""

    job_index: int  # row in the jobs list
    job_id: str
    order_date: pd.Timestamp
    cfg: dict
    qty: int
    effort: dict
    lines: list[dict]  # purchase-order lines (supply.place_order)
    ready: pd.Timestamp  # the day the last part arrived
    start_week: int
    end_week: int
    hours: float


def purchase_lines(cfg: dict, qty: int) -> list[tuple[str, float, str]]:
    """What purchasing buys for one job: the BOM for `qty` units, scrap allowance on kg."""
    return [
        (part, round(per_unit * qty * cm.SCRAP_FACTOR, 1), uom)
        if uom == "kg"
        else (part, float(per_unit * qty), uom)
        for part, per_unit, uom in cm.bom(cfg)
    ]


def shop_operations(cfg: dict, qty: int, effort: dict) -> list[tuple[str, float]]:
    """True hours per routing operation for the whole job, mapped to work centers.

    Routing hours per unit, after the learning curve, times the job's drawn effort.
    """
    batch = qty * qty**cm.LEARNING_EXPONENT
    return [
        (shop.OPERATION_WC[op], labor * batch * effort["hours_factor"])
        for op, labor, _ in cm.routing(cfg)
    ]


def first_work_week(ready: pd.Timestamp) -> int:
    """Parts arriving on a weekend are worked from the next Monday."""
    week = shop.week_of(ready)
    return week + 1 if ready.weekday() >= 5 else week


def start_order(rng, world: "World", job_index, job_id, order_date, cfg, qty, customer_factor):
    """Buy every part from a supplier, then book the job in the shop when the parts are in."""
    lines = [
        supply.place_order(rng, world.suppliers, part, q, uom, order_date, world.prices)
        for part, q, uom in purchase_lines(cfg, qty)
    ]  # fmt: skip
    ready = max(line["arrival"] for line in lines)
    effort = cm.draw_effort(cfg, rng, customer_factor)
    ops = shop_operations(cfg, qty, effort)
    start = first_work_week(ready)
    end = world.floor.run_job(job_id, ops, shop.week_start(start))
    order = Order(job_index, job_id, order_date, cfg, qty, effort, lines, ready, start, end,
                  sum(h for _, h in ops))  # fmt: skip
    world.orders.append(order)
    return order


@dataclass
class World:
    """Everything the history simulation carries from one quote to the next."""

    suppliers: list
    prices: pd.DataFrame
    floor: shop.Shop = dc_field(default_factory=shop.Shop)
    pending: list = dc_field(default_factory=list)  # heap of (order_date, job_index, args)
    orders: list[Order] = dc_field(default_factory=list)

    def release(self, rng, until) -> None:
        """Turn every won quote whose order date has come into an order, oldest first (FIFO)."""
        while self.pending and self.pending[0][0] <= until:
            _, _, args = heapq.heappop(self.pending)
            start_order(rng, self, *args)


def ship_date_of(order: Order) -> pd.Timestamp:
    """Friday of the week the last operation ended, plus packing and pickup."""
    friday = shop.week_start(order.end_week) + pd.Timedelta(days=4)
    return friday + pd.Timedelta(days=shop.SHIP_DAYS_AFTER_FINISH)


def paid_prices(order: Order) -> dict[str, float]:
    """What this job's suppliers actually charged, per component."""
    return {line["part_number"]: line["unit_price"] for line in order.lines}


def finish_order(rng, order: Order, row: dict, world: World) -> None:
    """Fill the job's ship date and, if it shipped before today, its actual costs."""
    row["order_date"] = iso(order.order_date)
    family = order.cfg["product_family"]
    row["promised_ship_date"] = iso(
        order.order_date + pd.Timedelta(days=PROMISED_LEAD_DAYS[family])
    )
    ship = ship_date_of(order)
    if ship >= TODAY:  # still in the shop or waiting for parts: no cost yet (audit B2)
        return
    index = commodity.prices_on(world.prices, order.order_date)
    overtime = world.floor.overtime_share(order.job_id)
    years = years_since_start(row["quote_date"])
    actual = cm.job_unit_cost(
        order.cfg, order.qty, index, years, order.effort, overtime, paid_prices(order)
    )
    row["ship_date"] = iso(ship)
    row["actual_material_cost"] = round(actual["material"] * order.qty, 2)
    row["actual_labor_cost"] = round(actual["labor"] * order.qty, 2)
    row["actual_unit_cost"] = round(actual["total"], 2)
    if actual["overrun"]:
        row["notes"] = "major problem - parts scrapped and rebuilt"
    elif actual["rework"] and rng.random() < 0.7:
        row["notes"] = "rework after failed test - retested OK"


def pick_family(rng: np.random.Generator, customer: pd.Series) -> str:
    """Panelboard first (its segment share), else transformer or enclosure as before."""
    if rng.random() < customer["_p_panelboard"]:
        return "panelboard"
    return "transformer" if rng.random() < customer["_p_transformer"] else "enclosure"


def draw_quote_stream(rng, customers, catalog, n_jobs: int) -> list[tuple]:
    """Who asks for what, how many, in quote order: (customer row, item row, quantity).

    Drawn before any pricing so the shop can be sized on this world's demand.
    """
    by_family = {fam: catalog[catalog["product_family"] == fam] for fam in families.NORTH}
    weights = {fam: popularity(len(items), rng) for fam, items in by_family.items()}
    cust_weights = (customers["_volume"] / customers["_volume"].sum()).to_numpy()
    stream = []
    for _ in range(n_jobs):
        cust = customers.iloc[rng.choice(len(customers), p=cust_weights)]
        family = pick_family(rng, cust)
        item = by_family[family].iloc[rng.choice(len(by_family[family]), p=weights[family])]
        stream.append((cust, item, pick_quantity(rng, family)))
    return stream


SIZING_HIT_RATE = 0.5  # the plant expects to win about half of what it quotes
SIZING_LOAD = 0.88  # and staffs so the expected work fills 88% of regular hours
HISTORY_WEEKS = (HISTORY_END - HISTORY_START).days / 7


def size_capacity(stream: list[tuple], catalog: pd.DataFrame) -> dict[str, float]:
    """Regular weekly hours per work center, sized on this world's quoted demand.

    Standard routing hours (after the learning curve) of every quote x the expected hit
    rate, spread over the history's weeks, divided by the target load; rounded to 5 h.
    Sizing on each world's own demand keeps every seed's shop realistically busy
    (audit 4b R1: hours fixed on seed 42 overloaded seed 2026 most weeks).
    """
    demand = dict.fromkeys(shop.WORK_CENTERS, 0.0)
    for _, item, qty in stream:
        for op, labor, _ in cm.routing(item_config(item)):
            demand[shop.OPERATION_WC[op]] += labor * qty * qty**cm.LEARNING_EXPONENT
    return {
        wc: max(5.0, 5 * round(hours * SIZING_HIT_RATE / HISTORY_WEEKS / SIZING_LOAD / 5))
        for wc, hours in demand.items()
    }


def make_jobs(
    rng, customers, catalog, prices, suppliers, estimator_biases, n_jobs: int
) -> tuple[pd.DataFrame, World]:
    """Three years of quotes and the orders they became.

    Quotes come in date order. Before each quote, every won quote whose order date has
    come is released to purchasing and the shop (FIFO), so the estimators feel the real
    booked load when they price, and ship dates come out of the queue.
    """
    span_days = (HISTORY_END - HISTORY_START).days
    quote_dates = sorted(
        HISTORY_START + pd.to_timedelta(rng.integers(0, span_days + 1, n_jobs), "D")
    )

    stream = draw_quote_stream(rng, customers, catalog, n_jobs)
    last_estimate: dict[str, float] = {}  # part number -> last estimated unit cost
    capacity = size_capacity(stream, catalog)
    world = World(suppliers=suppliers, prices=prices, floor=shop.Shop(capacity=capacity))
    factor_of = dict(zip(customers["customer_id"], customers["_labor_factor"], strict=True))

    rows = []
    for i, (quote_date, (cust, item, qty)) in enumerate(zip(quote_dates, stream, strict=True)):
        world.release(rng, quote_date)
        cfg = item_config(item)

        prices_now = commodity.prices_on(prices, quote_date)
        years = years_since_start(quote_date)
        true_cost = cm.expected_unit_cost(cfg, qty, prices_now, years)["total"]
        quoted, est_cost = estimator_quote(
            cfg,
            qty,
            quote_date,
            cust["segment"],
            prices,
            rng,
            bias=estimator_biases[rng.integers(N_ESTIMATORS)],
            workload=world.floor.booked_load(quote_date),
            anchor=last_estimate.get(item["part_number"]),
        )
        last_estimate[item["part_number"]] = est_cost
        won = rng.random() < win_probability(quoted, competitor_price(true_cost, rng))

        job_id = f"J{100001 + i}"
        rows.append(
            {
                "job_id": job_id,
                "customer_id": cust["customer_id"],
                "part_number": item["part_number"],
                "quantity": qty,
                "quote_date": iso(quote_date),
                "requested_ship_date": iso(
                    quote_date + pd.Timedelta(days=int(rng.integers(21, 61)))
                ),
                "order_date": None,
                "promised_ship_date": None,
                "ship_date": None,
                "quoted_unit_price": quoted,
                "status": "won" if won else "lost",
                "actual_material_cost": None,
                "actual_labor_cost": None,
                "actual_unit_cost": None,
                "notes": None,
            }
        )
        if won:
            order_date = quote_date + pd.Timedelta(days=int(rng.integers(*ORDER_LAG_DAYS)))
            args = (i, job_id, order_date, cfg, qty, factor_of[cust["customer_id"]])
            heapq.heappush(world.pending, (order_date, i, args))
    world.release(rng, pd.Timestamp.max)

    for order in sorted(world.orders, key=lambda o: o.job_index):
        row = rows[order.job_index]
        finish_order(rng, order, row, world)
    for row in rows:
        if row["notes"] is None and rng.random() < 0.15:
            row["notes"] = str(rng.choice(ROUTINE_NOTES))
    return pd.DataFrame(rows), world


def purchase_orders_table(world: World) -> pd.DataFrame:
    """Every purchase-order line, received or still open, as the ERP records it.

    The ERP knows the promised date, a revised date only if the supplier announced the
    slip, and the receipt date once the goods are in (blank while open).
    """
    rows = []
    lines = [
        (o, line) for o in sorted(world.orders, key=lambda o: o.order_date) for line in o.lines
    ]
    for n, (order, line) in enumerate(lines):
        received = line["arrival"] if line["arrival"] < TODAY else None
        revised = line["revised"]
        rows.append(
            {
                "po_number": f"PO-{100001 + n}",
                "supplier_id": line["supplier"].supplier_id,
                "part_number": line["part_number"],
                "job_id": order.job_id,
                "qty": line["qty"],
                "uom": line["uom"],
                "unit_price": round(line["unit_price"], 2),
                "order_date": iso(order.order_date),
                "promised_date": iso(line["promised"]),
                # A revised date is only known once announced (before the goods arrive).
                "revised_date": iso(revised) if revised is not None else None,
                "received_date": iso(received) if received is not None else None,
            }
        )
    return pd.DataFrame(rows)


def late_cause(order: Order, ship: pd.Timestamp, promised: pd.Timestamp) -> str:
    """Why a job shipped after its promised date (truth only).

    The part that arrived last set the start. If it did not slip, the shop's backlog made
    the job late; if its slip alone covers the delay, late parts did; otherwise both.
    """
    days_late = (ship - promised).days
    if days_late <= 0:
        return "on time"
    slip = max(order.lines, key=lambda line: line["arrival"])["slip_days"]
    if slip == 0:
        return "shop backlog"
    return "late parts" if slip >= days_late else "late parts and shop backlog"


def truth_tables(world: World, jobs: pd.DataFrame, customers: pd.DataFrame) -> dict:
    """What really happened, for evals only (never in the ERP, never read by Forge)."""
    po = purchase_orders_table(world)
    lines = [line for o in sorted(world.orders, key=lambda o: o.order_date) for line in o.lines]
    po_truth = pd.DataFrame(
        {
            "po_number": po["po_number"],
            "true_arrival": [iso(line["arrival"]) for line in lines],
            "slip_days": [line["slip_days"] for line in lines],
            "slip_cause": [line["cause"] for line in lines],
            "announced": [line["revised"] is not None for line in lines],
        }
    )
    by_id = jobs.set_index("job_id")
    job_rows = []
    for o in world.orders:
        ship = ship_date_of(o)
        promised = pd.Timestamp(by_id.loc[o.job_id, "promised_ship_date"])
        job_rows.append(
            {
                "job_id": o.job_id,
                "parts_ready": iso(o.ready),
                "start_week": iso(shop.week_start(o.start_week)),
                "end_week": iso(shop.week_start(o.end_week)),
                "true_ship_date": iso(ship),
                "hours": round(o.hours, 2),
                "overtime_share": round(world.floor.overtime_share(o.job_id), 4),
                "wait_parts_days": (o.ready - o.order_date).days,
                "shop_days": (ship - o.ready).days,
                "late_cause": late_cause(o, ship, promised),
            }
        )
    supplier_truth = pd.DataFrame(
        [
            {
                "supplier_id": s.supplier_id,
                "on_time": s.on_time,
                "slip_mean_days": s.slip_mean,
                "announce_share": s.announce,
                "price_bias": s.price_bias,
            }
            for s in world.suppliers
        ]
    )
    return {
        "po_truth": po_truth,
        "job_truth": pd.DataFrame(job_rows),
        "wc_week": world.floor.weekly_load(),
        "supplier_truth": supplier_truth,
        "customer_truth": customers[["customer_id", "_labor_factor"]].rename(
            columns={"_labor_factor": "labor_factor"}
        ),
    }


# --- Current state: open quotes, inventory ----------------------------------------
def make_open_quotes(rng, customers, catalog, prices, n: int = 40) -> pd.DataFrame:
    """Quotes sent in the last ~7 weeks that customers have not answered yet."""
    rows = []
    for i in range(n):
        cust = customers.iloc[rng.integers(len(customers))]
        item = catalog.iloc[rng.integers(len(catalog))]
        cfg = item_config(item)
        qty = pick_quantity(rng, cfg["product_family"])
        quote_date = pd.Timestamp("2026-10-01") + pd.Timedelta(days=int(rng.integers(0, 50)))
        quoted, est_cost = estimator_quote(cfg, qty, quote_date, cust["segment"], prices, rng)
        rows.append(
            {
                "quote_id": f"Q-2026-{i + 1:04d}",
                "customer_id": cust["customer_id"],
                "part_number": item["part_number"],
                "quantity": qty,
                "quote_date": iso(quote_date),
                "valid_until": iso(quote_date + pd.Timedelta(days=30)),
                "est_unit_cost": est_cost,
                "quoted_unit_price": quoted,
                # Firm: the price holds whatever metal does. Index-linked: metal is
                # adjusted at shipment, so a copper move needs no repricing.
                "price_basis": "firm" if rng.random() < 0.7 else "index-linked",
                "status": "open",
            }
        )
    return pd.DataFrame(rows)


def make_inventory(rng, components: pd.DataFrame) -> pd.DataFrame:
    """On-hand stock of each purchased component."""
    rows = []
    for _, comp in components.iterrows():
        on_hand = rng.integers(20, 200) if comp["uom"] == "ea" else rng.integers(500, 8000)
        rows.append(
            {
                "part_number": comp["part_number"],
                "location": "MAIN",
                "on_hand_qty": int(on_hand),
                "uom": comp["uom"],
                "last_count_date": iso(TODAY - pd.Timedelta(days=int(rng.integers(1, 60)))),
            }
        )
    return pd.DataFrame(rows)


# --- Deliberate mess ------------------------------------------------------------
# Real ERPs are messy. Each function below adds one kind of mess that
# foundation/ must clean up. They return new tables and never edit in place.
LB_PER_KG = 2.20462
MISSING_COLUMNS = {
    "jobs": ["requested_ship_date", "quoted_unit_price", "actual_labor_cost", "promised_ship_date"],
    "purchase_orders": ["unit_price", "promised_date"],
    "items": ["description"],
    "customers": ["region", "payment_terms"],
    "boms": ["qty"],
}


def add_duplicate_parts(items, jobs, rng, share=0.05):
    """Give ~5% of finished items a second, legacy part number, and move some of
    their jobs onto it, so the same product appears under two numbers."""
    items, jobs = items.copy(), jobs.copy()
    finished = items[items["item_type"] == "finished"]
    picked = finished.sample(frac=share, random_state=rng)
    legacy = picked.copy()
    legacy["part_number"] = [f"L{40001 + i}" for i in range(len(legacy))]
    legacy["description"] = legacy["description"].str.replace(" ", ",", n=2).str.lower()
    for old, new in zip(picked["part_number"], legacy["part_number"], strict=True):
        on_old = jobs.index[jobs["part_number"] == old]
        moved = on_old[rng.random(len(on_old)) < 0.4]
        jobs.loc[moved, "part_number"] = new
    return pd.concat([items, legacy], ignore_index=True), jobs


def add_quote_rows(jobs, rng, share=0.05):
    """Copy the original quote record of ~5% of won jobs back into the jobs table,
    the way quotes and orders end up mixed in one ERP table."""
    won = jobs[jobs["status"] == "won"]
    quotes = won.sample(frac=share, random_state=rng).copy()
    quotes["job_id"] = "Q" + quotes["job_id"].str[1:]
    quotes["status"] = "quote"
    cost_cols = ["order_date", "promised_ship_date", "ship_date",  # a quote is not an order
                 "actual_material_cost", "actual_labor_cost", "actual_unit_cost"]  # fmt: skip
    quotes[cost_cols] = None
    quotes["notes"] = "quote - see order"
    mixed = pd.concat([jobs, quotes], ignore_index=True)
    return mixed.sort_values(["quote_date", "job_id"], kind="mergesort", ignore_index=True)


def add_cancelled(jobs, rng, share=0.03):
    """Mark ~3% of won jobs as cancelled, leaving the partial costs booked before
    cancellation. Their unit cost looks cheap and would mislead a model."""
    jobs = jobs.copy()
    won = jobs.index[(jobs["status"] == "won") & jobs["actual_unit_cost"].notna()]
    picked = rng.choice(won, size=int(len(won) * share), replace=False)
    material = jobs.loc[picked, "actual_material_cost"] * rng.uniform(0.2, 0.6, len(picked))
    labor = jobs.loc[picked, "actual_labor_cost"] * rng.uniform(0.0, 0.3, len(picked))
    jobs.loc[picked, "status"] = "cancelled"
    jobs.loc[picked, "actual_material_cost"] = material.round(2)
    jobs.loc[picked, "actual_labor_cost"] = labor.round(2)
    unit = (material + labor * (1 + cm.OVERHEAD_RATE)) / jobs.loc[picked, "quantity"]
    jobs.loc[picked, "actual_unit_cost"] = unit.round(2)
    jobs.loc[picked, "notes"] = "cancelled by customer"
    return jobs


def add_outliers(jobs, rng, share=0.005):
    """Typo-style errors on ~0.5% of won jobs: unit cost off by a factor of 10."""
    jobs = jobs.copy()
    won = jobs.index[(jobs["status"] == "won") & jobs["actual_unit_cost"].notna()]
    picked = rng.choice(won, size=max(1, int(len(won) * share)), replace=False)
    factor = rng.choice([10.0, 0.1], size=len(picked))
    jobs.loc[picked, "actual_unit_cost"] = (jobs.loc[picked, "actual_unit_cost"] * factor).round(2)
    return jobs


def mix_units(boms, rng, share=0.3):
    """Record ~30% of kg BOM lines in pounds instead."""
    boms = boms.copy()
    kg_rows = boms.index[boms["uom"] == "kg"]
    picked = kg_rows[rng.random(len(kg_rows)) < share]
    boms.loc[picked, "qty"] = (boms.loc[picked, "qty"] * LB_PER_KG).round(2)
    boms.loc[picked, "uom"] = "lb"
    return boms


def add_missing(table, columns, rng, share=0.03):
    """Blank out ~3% of the values in the given columns."""
    table = table.copy()
    for col in columns:
        blank = rng.random(len(table)) < share
        table[col] = table[col].astype(object).where(~blank, None)
    return table


def add_repeated_pos(pos, rng, share=0.01):
    """Enter ~1% of purchase-order lines twice (a double click in the ERP)."""
    repeats = pos.sample(frac=share, random_state=rng)
    mixed = pd.concat([pos, repeats], ignore_index=True)
    return mixed.sort_values(["order_date", "po_number"], kind="mergesort", ignore_index=True)


def add_unknown_supplier(pos, rng, n=3):
    """A few lines name a supplier code missing from the supplier master (an old vendor
    deleted at the system migration): Foundation must send them to review."""
    pos = pos.copy()
    # Only on lines entered once: on a repeated line the orphan could land on the copy
    # Foundation quarantines and never reach review (audit R2, 10% of mess seeds).
    single = pos.index[~pos["po_number"].duplicated(keep=False)]
    picked = rng.choice(single, size=min(n, len(single)), replace=False)
    pos.loc[picked, "supplier_id"] = "S099"
    return pos


# --- The error ledger: every planted error, cell by cell (SPEC 1.6; truth only) -------
# Which Foundation rule should catch each kind ("none" = left for Forge by policy).
DETECTED_BY = {
    "legacy_part_number": "identity merge",
    "job_moved_to_legacy_part": "remap to master",
    "quote_row_in_jobs": "dataset filter",
    "cancelled_partial_cost": "dataset filter",
    "x10_typo": "outlier review",
    "kg_recorded_as_lb": "unit conversion",
    "repeated_po_line": "repeated primary key",
    "unknown_supplier": "orphan reference",
    "blank_value": "none (left for Forge)",
}
KEYS = {"jobs": "job_id", "items": "part_number", "customers": "customer_id",
        "purchase_orders": "po_number"}  # fmt: skip


def row_key(table: str, row: pd.Series) -> str:
    if table == "boms":
        return f"{row['parent_part']}|{row['line_no']}"  # Foundation's composite-key form
    return str(row[KEYS[table]])


def entry(table, key, column, kind, original, corrupted) -> dict:
    def text(value):
        return (
            None if value is None or (isinstance(value, float) and np.isnan(value)) else str(value)
        )

    return {
        "source": "lakeshore_erp", "table": table, "key": key, "column": column,
        "kind": kind, "original": text(original), "corrupted": text(corrupted),
        "detected_by": DETECTED_BY[kind],
    }  # fmt: skip


def changed_cells(table, before, after, column, kind) -> list[dict]:
    """Rows present in both whose `column` changed (aligned by key, not by position)."""
    b = before.set_index(before.apply(lambda r: row_key(table, r), axis=1))[column]
    a = after.set_index(after.apply(lambda r: row_key(table, r), axis=1))[column]
    b = b[~b.index.duplicated(keep="first")]  # a repeated PO line: compare its first copy
    a = a[~a.index.duplicated(keep="first")]
    common = b.index.intersection(a.index)
    old, new = b.loc[common], a.loc[common]
    differs = ~((old == new) | (old.isna() & new.isna()))
    return [entry(table, k, column, kind, old[k], new[k]) for k in common[differs.to_numpy()]]


def master_of_legacy(before: pd.DataFrame, after: pd.DataFrame) -> dict[str, str]:
    """Each new legacy part number -> the catalog part with the same configuration."""
    fields = [
        "product_family",
        *sorted({f for n in families.NORTH for f in families.FAMILIES[n].FIELDS}),
    ]
    finished = before[before["item_type"] == "finished"]  # components have no config
    signature = finished.set_index(joined(finished[fields]))["part_number"]
    new = after[~after["part_number"].isin(before["part_number"])]
    return dict(zip(new["part_number"], joined(new[fields]).map(signature), strict=True))


def joined(df: pd.DataFrame) -> pd.Series:
    return df.apply(lambda col: col.map(lambda v: "" if pd.isna(v) else str(v))).agg(
        "|".join, axis=1
    )


def add_mess(
    tables: dict[str, pd.DataFrame], rng, ledger: list[dict] | None = None
) -> dict[str, pd.DataFrame]:
    """Apply all deliberate mess to clean tables; record every planted error in `ledger`.

    The ledger is built by comparing each table just before and after each step, so the
    mess functions (and their random draws) are exactly the ones used before Step 4d.
    """
    t = dict(tables)
    log = ledger if ledger is not None else []

    items, jobs = t["items"], t["jobs"]
    t["items"], t["jobs"] = add_duplicate_parts(items, jobs, rng)
    master = master_of_legacy(items, t["items"])
    for legacy, true_part in master.items():
        log.append(entry("items", legacy, "part_number", "legacy_part_number", true_part, legacy))
    log += changed_cells("jobs", jobs, t["jobs"], "part_number", "job_moved_to_legacy_part")

    jobs = t["jobs"]
    t["jobs"] = add_quote_rows(jobs, rng)
    for _, row in t["jobs"][~t["jobs"]["job_id"].isin(jobs["job_id"])].iterrows():
        log.append(entry("jobs", row["job_id"], "status", "quote_row_in_jobs", None, "quote"))

    jobs = t["jobs"]
    t["jobs"] = add_cancelled(jobs, rng)
    log += changed_cells("jobs", jobs, t["jobs"], "status", "cancelled_partial_cost")

    jobs = t["jobs"]
    t["jobs"] = add_outliers(jobs, rng)
    log += changed_cells("jobs", jobs, t["jobs"], "actual_unit_cost", "x10_typo")

    boms = t["boms"]
    t["boms"] = mix_units(boms, rng)
    log += changed_cells("boms", boms, t["boms"], "uom", "kg_recorded_as_lb")

    pos = t["purchase_orders"]
    t["purchase_orders"] = add_repeated_pos(pos, rng)
    for po in t["purchase_orders"]["po_number"][t["purchase_orders"]["po_number"].duplicated()]:
        log.append(entry("purchase_orders", po, None, "repeated_po_line", None, po))
    pos = t["purchase_orders"]
    t["purchase_orders"] = add_unknown_supplier(pos, rng)
    log += changed_cells("purchase_orders", pos, t["purchase_orders"], "supplier_id",
                         "unknown_supplier")  # fmt: skip

    for name, columns in MISSING_COLUMNS.items():
        before = t[name]
        t[name] = add_missing(before, columns, rng)
        for column in columns:
            log += [
                e for e in changed_cells(name, before, t[name], column, "blank_value")
                if e["corrupted"] is None
            ]  # fmt: skip
    return t


# --- Assemble and save --------------------------------------------------------
def build_world(
    seed: int = config.SEED, n_jobs: int = N_JOBS, messy: bool = True
) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """Build every ERP table and the truth tables in memory. Same seed -> identical tables.

    The mess uses its own random stream, so the clean data underneath is the
    same whether `messy` is True or False. The truth is never messy.
    """
    rng = np.random.default_rng(seed)
    fake = Faker("en_US")
    fake.seed_instance(seed)

    prices = commodity.load_prices(seed)
    customers = make_customers(rng, fake)
    catalog = make_catalog(rng)
    components = make_components(catalog)
    suppliers = supply.make_suppliers(rng, fake)
    # The estimators are the same four people whatever else the world adds: their
    # personal biases get their own random stream (a new world feature drawing from the
    # main stream once reshuffled them and moved the hit rate from 0.53 to 0.36).
    biases = np.random.default_rng([seed, 2]).lognormal(0, ESTIMATOR_BIAS_SIGMA, N_ESTIMATORS)
    jobs, world = make_jobs(rng, customers, catalog, prices, suppliers, biases, n_jobs)

    tables = {
        "customers": customers.drop(
            columns=["_volume", "_p_transformer", "_p_panelboard", "_labor_factor"]
        ),
        "items": pd.concat([catalog, components], ignore_index=True),
        "boms": make_boms(catalog),
        "routings": make_routings(catalog),
        "jobs": jobs,
        "commodity_prices": commodity.to_erp_table(prices),
        "open_quotes": make_open_quotes(rng, customers, catalog, prices),
        "inventory": make_inventory(rng, components),
        "suppliers": supply.suppliers_table(suppliers),
        "supplier_items": supply.supplier_items_table(suppliers, components),
        "purchase_orders": purchase_orders_table(world),
        "work_centers": shop.work_centers_table(world.floor.capacity),
    }
    truth = truth_tables(world, jobs, customers)
    truth["meta"] = pd.DataFrame({"seed": [seed], "n_jobs": [n_jobs]})
    if messy:
        ledger: list[dict] = []
        tables = add_mess(tables, np.random.default_rng([seed, 1]), ledger)
        truth["ledger"] = pd.DataFrame(
            ledger, columns=list(entry("jobs", "", "", "x10_typo", 1, 1))
        )
    return tables, truth


def build_erp(
    seed: int = config.SEED, n_jobs: int = N_JOBS, messy: bool = True
) -> dict[str, pd.DataFrame]:
    """Only the ERP tables of `build_world` (what a customer would hand over)."""
    return build_world(seed, n_jobs, messy)[0]


def write_erp(tables: dict[str, pd.DataFrame], path: Path) -> Path:
    """Write all tables to a fresh SQLite file (any old file is replaced)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    with sqlite3.connect(path) as conn:
        for name, table in tables.items():
            table.to_sql(name, conn, index=False)
    return path


def generate(seed: int = config.SEED, n_jobs: int = N_JOBS) -> Path:
    """Build the ERP (erp.sqlite) and its truth (truth/north.sqlite, evals only)."""
    tables, truth = build_world(seed, n_jobs)
    path = write_erp(tables, config.ERP_DB)
    write_erp(truth, config.TRUTH_DB)
    for name, table in tables.items():
        print(f"{name:18s} {len(table):6d} rows")
    print(f"Wrote {path} and {config.TRUTH_DB}")
    return path
