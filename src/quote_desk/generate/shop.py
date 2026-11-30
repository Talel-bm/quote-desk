"""The shop floor of the fictional plant: weekly hour buckets per work center (Step 4b).

Why buckets and not an event simulator (owner decision, no new dependency): ship dates
and shop load only need to come out of a queue at week resolution. Each work center has
regular hours per week plus an overtime cap. Jobs are booked in the order they were won
(FIFO by order date). A job starts in the week its last part arrives; each operation
fills its work center's remaining regular hours first, then overtime, then spills into
later weeks (backlog). An operation may start in the week the previous one ended.

The shop never sees costs: it returns which weeks a job used and how much of each week
was overtime, and the cost model turns that into an overtime premium afterwards.
"""

from collections import defaultdict
from dataclasses import dataclass, field

import pandas as pd

# Monday of the first week. History starts Wed 2023-11-01; weeks run Monday-Sunday.
WEEK_ZERO = pd.Timestamp("2023-10-30")

# Work center -> (name, regular hours per week). Sized on the measured demand of the
# current product mix (mean weekly routing hours of won jobs at a ~0.5 hit rate / ~0.88).
WORK_CENTERS = {
    "WC-WIND": ("Coil winding", 195.0),
    "WC-CORE": ("Core stacking", 108.0),
    "WC-ASSY": ("Assembly", 150.0),
    "WC-TEST": ("Test bay", 37.0),
    "WC-FAB": ("Sheet metal, weld and paint", 215.0),
    "WC-WIRE": ("Wiring and bus assembly", 120.0),
}
OVERTIME_CAP = 0.25  # overtime up to 25% of regular hours per week
OPERATION_WC = {
    "coil winding": "WC-WIND",
    "core stacking": "WC-CORE",
    "assembly": "WC-ASSY",
    "test": "WC-TEST",
    "enclosure and paint": "WC-FAB",
    "cut and bend": "WC-FAB",
    "weld": "WC-FAB",
    "finish": "WC-FAB",
    "box fab": "WC-FAB",
    "bus assembly": "WC-WIRE",
    "wiring": "WC-WIRE",
    "breaker install": "WC-ASSY",
}
SHIP_DAYS_AFTER_FINISH = 3  # packing and pickup after the last operation's week ends


def week_of(date) -> int:
    """Index of the Monday-to-Sunday week that contains `date`."""
    return (pd.Timestamp(date) - WEEK_ZERO).days // 7


def week_start(week: int) -> pd.Timestamp:
    return WEEK_ZERO + pd.Timedelta(weeks=week)


def is_shutdown(week: int) -> bool:
    """The plant closes the week that contains Christmas Day."""
    start = week_start(week)
    christmas = pd.Timestamp(year=start.year, month=12, day=25)
    return start <= christmas < start + pd.Timedelta(days=7)


def nominal_capacity() -> dict[str, float]:
    """Regular weekly hours per work center before sizing on demand (tests, small worlds)."""
    return {wc: hours for wc, (_, hours) in WORK_CENTERS.items()}


def regular_hours(wc: str, week: int, capacity: dict[str, float] | None = None) -> float:
    if is_shutdown(week):
        return 0.0
    return (capacity or nominal_capacity())[wc]


@dataclass
class Booking:
    """Hours one operation of one job got in one week, and whether they were overtime."""

    job_id: str
    wc: str
    week: int
    regular: float
    overtime: float


@dataclass
class Shop:
    """Hours already booked per (work center, week); bookings are kept for the truth."""

    used_regular: dict = field(default_factory=lambda: defaultdict(float))
    used_overtime: dict = field(default_factory=lambda: defaultdict(float))
    bookings: dict = field(default_factory=lambda: defaultdict(list))  # job_id -> list
    capacity: dict[str, float] = field(default_factory=nominal_capacity)  # regular h / week

    def book(self, job_id: str, wc: str, hours: float, first_week: int) -> int:
        """Book `hours` on `wc` from `first_week` on; return the week the work ends.

        Regular hours first, then overtime up to the cap, then the next week.
        """
        week, left = first_week, hours
        while True:
            cap = regular_hours(wc, week, self.capacity)
            free_regular = max(0.0, cap - self.used_regular[wc, week])
            free_overtime = max(0.0, cap * OVERTIME_CAP - self.used_overtime[wc, week])
            regular = min(left, free_regular)
            overtime = min(left - regular, free_overtime)
            if regular + overtime > 0:
                self.used_regular[wc, week] += regular
                self.used_overtime[wc, week] += overtime
                self.bookings[job_id].append(Booking(job_id, wc, week, regular, overtime))
                left -= regular + overtime
            if left <= 1e-9:
                return week
            week += 1

    def run_job(self, job_id: str, operations: list[tuple[str, float]], ready) -> int:
        """Book a job's operations in routing order from the week its parts are ready.

        Returns the week the last operation ends.
        """
        week = week_of(ready)
        for wc, hours in operations:
            if hours > 0:
                week = self.book(job_id, wc, hours, week)
        return week

    def booked_load(self, date, weeks: int = 4) -> float:
        """Booked hours over regular capacity in the `weeks` starting with `date`'s week.

        What the estimators feel as "the shop is busy" when they write a quote.
        """
        first = week_of(date)
        booked = capacity = 0.0
        for wc in WORK_CENTERS:
            for week in range(first, first + weeks):
                booked += self.used_regular[wc, week] + self.used_overtime[wc, week]
                capacity += regular_hours(wc, week, self.capacity)
        return booked / capacity if capacity else 0.0

    def overtime_share(self, job_id: str) -> float:
        """Share of a job's hours worked in weeks' overtime, spread fairly over the week.

        A week's overtime premium is shared by every job that worked in that work center
        that week, in proportion to its hours (not charged only to the last job booked).
        """
        hours = premium = 0.0
        for b in self.bookings.get(job_id, []):
            total = self.used_regular[b.wc, b.week] + self.used_overtime[b.wc, b.week]
            share = self.used_overtime[b.wc, b.week] / total if total else 0.0
            job_hours = b.regular + b.overtime
            hours += job_hours
            premium += job_hours * share
        return premium / hours if hours else 0.0

    def weekly_load(self) -> pd.DataFrame:
        """One row per work center and week: capacity, regular and overtime hours used."""
        keys = sorted(set(self.used_regular) | set(self.used_overtime))
        return pd.DataFrame(
            [
                {
                    "wc_id": wc,
                    "week_start": week_start(week).strftime("%Y-%m-%d"),
                    "regular_capacity": regular_hours(wc, week, self.capacity),
                    "regular_used": round(self.used_regular[wc, week], 2),
                    "overtime_used": round(self.used_overtime[wc, week], 2),
                }
                for wc, week in keys
            ]
        )


def work_centers_table(capacity: dict[str, float] | None = None) -> pd.DataFrame:
    """The ERP's work-center master: name, regular weekly hours and the overtime cap."""
    capacity = capacity or nominal_capacity()
    return pd.DataFrame(
        [
            {
                "wc_id": wc,
                "name": name,
                "weekly_hours": capacity[wc],
                "overtime_cap_hours": capacity[wc] * OVERTIME_CAP,
            }
            for wc, (name, _) in WORK_CENTERS.items()
        ]
    )
