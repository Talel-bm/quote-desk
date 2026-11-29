"""Time as a dependency: real time in the app, simulated time in replays and tests."""

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """The real clock."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class SimClock:
    """Another clock moved forward by a number of days: the demo's business date.

    Shared by the API and the worker, so moving it moves time for every process step.
    """

    def __init__(self, base: Clock, offset_days: int = 0) -> None:
        self.base, self.offset_days = base, offset_days

    def now(self) -> datetime:
        return self.base.now() + timedelta(days=self.offset_days)


class FixedClock:
    """A clock that only moves when told to (tests and simulations)."""

    def __init__(self, start: datetime) -> None:
        self.current = start

    def now(self) -> datetime:
        return self.current
