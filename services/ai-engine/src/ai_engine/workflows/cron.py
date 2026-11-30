"""Five-field cron schedules (minute hour day-of-month month day-of-week), UTC, standard library only.

Supports `*`, numbers, ranges `a-b`, lists `a,b` and steps `*/n` / `a-b/n`. Day-of-week 0 or 7 is Sunday.
When both day fields are restricted, a time matches if EITHER matches (classic cron). Schedules that would
fire more often than every `MIN_INTERVAL_MINUTES` are refused.
"""

import itertools
from datetime import UTC, datetime, timedelta

MIN_INTERVAL_MINUTES = 5
FIELDS = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


class CronError(ValueError):
    pass


def _field(text: str, lo: int, hi: int) -> set[int]:
    values: set[int] = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            if not s.isdigit() or int(s) < 1:
                raise CronError(f"invalid step in '{text}'")
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            if not (x.isdigit() and y.isdigit()):
                raise CronError(f"invalid range in '{text}'")
            a, b = int(x), int(y)
        elif part.isdigit():
            a = b = int(part)
            if step > 1:
                b = hi
        else:
            raise CronError(f"invalid value '{part}'")
        if not (lo <= a <= hi and lo <= b <= hi and a <= b):
            raise CronError(f"'{text}' is outside {lo}-{hi}")
        values.update(range(a, b + 1, step))
    return values


class Cron:
    def __init__(self, expression: str) -> None:
        parts = expression.split()
        if len(parts) != 5:
            raise CronError("a schedule has 5 fields: minute hour day month weekday")
        self.expression = " ".join(parts)
        self.minutes, self.hours, self.days, self.months, dows = (
            _field(p, lo, hi) for p, (lo, hi) in zip(parts, FIELDS, strict=True)
        )
        self.dows = {d % 7 for d in dows}
        self.any_day = parts[2] == "*"
        self.any_dow = parts[4] == "*"
        gaps = self._gaps()
        if gaps and min(gaps) < MIN_INTERVAL_MINUTES:
            raise CronError(f"a schedule may fire at most every {MIN_INTERVAL_MINUTES} minutes")

    def _day_ok(self, t: datetime) -> bool:
        dom = t.day in self.days
        dow = (t.isoweekday() % 7) in self.dows
        if self.any_day and self.any_dow:
            return True
        if self.any_day:
            return dow
        if self.any_dow:
            return dom
        return dom or dow

    def matches(self, t: datetime) -> bool:
        return (
            t.minute in self.minutes and t.hour in self.hours and t.month in self.months and self._day_ok(t)
        )

    def next_after(self, after: datetime) -> datetime:
        """The first matching minute strictly after `after` (searches up to ~5 years)."""
        t = after.astimezone(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(366 * 5 * 24):  # hour-sized jumps when the hour or day cannot match
            if t.month not in self.months or not self._day_ok(t):
                t = (t + timedelta(days=1)).replace(hour=0, minute=0)
                continue
            if t.hour not in self.hours:
                t = (t + timedelta(hours=1)).replace(minute=0)
                continue
            later = [m for m in sorted(self.minutes) if m >= t.minute]
            if later:
                return t.replace(minute=later[0])
            t = (t + timedelta(hours=1)).replace(minute=0)
        raise CronError("this schedule never fires")

    def _gaps(self) -> list[int]:
        # within one day: consecutive firing minutes (hours x minutes), including the wrap to the next hour/day
        times = sorted(h * 60 + m for h in self.hours for m in self.minutes)
        if len(times) < 2:
            return []
        gaps = [b - a for a, b in itertools.pairwise(times)]
        gaps.append(times[0] + 24 * 60 - times[-1])
        return gaps
