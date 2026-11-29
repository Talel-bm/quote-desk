"""The shop's open backlog on a date, per work center: a cost feature known at the quote.

Why: when the shop is overloaded, jobs are built on overtime (paid x1.5), so the same
product costs more. The ERP does not record overtime per job, but it does record which
orders are open: won jobs ordered before the date and not shipped by it. Their routing
hours x quantity, per work center, divided by that center's regular weekly hours, say how
many weeks of work are already waiting. Everything here is an ERP fact known on the quote
date (pre-registered amendment, evals/preregistration.yaml).
"""

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

PREFIX = "backlog_"


@dataclass
class Backlog:
    """Open orders and their hours per work center, loaded once from cleaned ERP tables."""

    order: np.ndarray  # order date of each won job (datetime64)
    ship: np.ndarray  # ship date, far future while not shipped
    weeks: np.ndarray  # job x work center: routing hours x qty / weekly regular hours
    centers: list[str]
    cache: dict = field(default_factory=dict)

    @property
    def columns(self) -> list[str]:
        return [PREFIX + c for c in self.centers]

    def on(self, date) -> dict[str, float]:
        """Weeks of open work per work center on `date` (orders before it, not shipped)."""
        day = np.datetime64(pd.Timestamp(date).normalize(), "ns")
        if day not in self.cache:
            open_then = (self.order < day) & (self.ship > day)
            total = self.weeks[open_then].sum(axis=0)
            self.cache[day] = dict(zip(self.columns, map(float, total), strict=True))
        return self.cache[day]


def load(jobs: pd.DataFrame, routings: pd.DataFrame, work_centers: pd.DataFrame) -> Backlog:
    """Build the backlog source from cleaned `jobs`, `routings` and `work_centers`.

    Only `won` jobs are orders (quotes, lost and cancelled jobs never occupy the shop).
    A job with no order date cannot be placed in time and is left out.
    """
    won = jobs[(jobs["status"] == "won") & jobs["order_date"].notna()]
    per_unit = routings.pivot_table(
        index="part_number", columns="work_center", values="labor_hours", aggfunc="sum"
    ).fillna(0.0)
    centers = [c for c in work_centers["wc_id"] if c in per_unit.columns]
    weekly = work_centers.set_index("wc_id")["weekly_hours"].reindex(centers).to_numpy(float)
    hours = per_unit.reindex(won["part_number"])[centers].fillna(0.0).to_numpy()
    hours = hours * won[["quantity"]].to_numpy(float)
    far = pd.Timestamp("2200-01-01")
    return Backlog(
        order=pd.to_datetime(won["order_date"]).to_numpy("datetime64[ns]"),
        ship=pd.to_datetime(won["ship_date"]).fillna(far).to_numpy("datetime64[ns]"),
        weeks=hours / weekly,
        centers=centers,
    )


def add_backlog(df: pd.DataFrame, backlog: Backlog) -> pd.DataFrame:
    """Add one backlog column per work center for each row's `quote_date`."""
    values = pd.DataFrame([backlog.on(d) for d in df["quote_date"]], index=df.index)
    return pd.concat([df.drop(columns=backlog.columns, errors="ignore"), values], axis=1)
