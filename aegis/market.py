"""End-of-day snapshots. Historical imports require explicit availability dates."""
import csv
import random
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from types import MappingProxyType

from .domain import Instrument, Kind, digest


@dataclass(frozen=True)
class Tick:
    symbol: str
    observed: date
    published: date
    available: date  # when this vintage could first have reached the decision engine
    price: int
    revision: int = 1
    executable: bool = True
    total_return_index: float | None = None


@dataclass(frozen=True)
class MarketSnapshot:
    day: date
    ticks: dict
    history: dict
    id: str

    @property
    def prices(self):
        return {k: v.price for k, v in self.ticks.items()}


class Market:
    def __init__(self, instruments, ticks):
        self.instruments = {i.symbol: i for i in instruments}
        self.quarantine = []
        self.by_release = defaultdict(list)
        seen = {}
        for tick in ticks:
            key = (tick.symbol, tick.observed, tick.revision)
            if (tick.symbol not in self.instruments or type(tick.price) is not int or tick.price <= 0
                    or tick.observed > tick.published or tick.published > tick.available or tick.revision < 1):
                self.quarantine.append(tick)
                continue
            if key in seen:
                if seen[key] != tick:
                    raise ValueError("conflicting vintage")
                continue
            seen[key] = tick
            self.by_release[tick.available].append(tick)
        self.days = sorted(self.by_release)

    def stream(self):
        known = defaultdict(dict)
        for day in self.days:
            for tick in self.by_release[day]:
                prior = known[tick.symbol].get(tick.observed)
                if prior is None or tick.revision > prior.revision:
                    known[tick.symbol][tick.observed] = tick
            ticks, history = {}, {}
            for symbol, rows in known.items():
                recent = [rows[d] for d in sorted(rows)[-253:]]
                ticks[symbol] = recent[-1]
                history[symbol] = tuple(q.total_return_index or q.price for q in recent)
            yield MarketSnapshot(day, MappingProxyType(ticks), MappingProxyType(history),
                                 digest([day, ticks, history]))

    def as_of(self, day):
        last = None
        for snap in self.stream():
            if snap.day > day:
                break
            last = snap
        return last


def import_quotes(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if row["executable"] not in ("0", "1"):
                raise ValueError("executable must be 0 or 1")
            yield Tick(row["symbol"], *(date.fromisoformat(row[k]) for k in ("observed", "published", "available")),
                       int(row["price_paise"]), int(row["revision"]), row["executable"] == "1",
                       float(row["total_return_index"]) if row.get("total_return_index") else None)


def sample_market(seed=17, start=date(2023, 8, 1), end=date(2025, 12, 31)):
    instruments = [
        Instrument("EQ-TECH", Kind.EQUITY, "Sable", "Technology", equity_fraction=1),
        Instrument("EQ-IND", Kind.EQUITY, "Lime", "Industrials", equity_fraction=1),
        Instrument("INDEX", Kind.ETF, "Index Trust", "Mixed", equity_fraction=1,
                   sectors=(("Technology", .4), ("Industrials", .6)), issuers=(("Sable", .4), ("Lime", .6))),
        Instrument("GILT", Kind.GSEC, "Treasury", "Government", 3, date(2026, 3, 31), 1.5, 650),
        Instrument("CREDIT", Kind.BOND, "Amber", "Credit", 2, date(2026, 6, 30), 1.8, 725),
        Instrument("BILL", Kind.BILL, "Treasury", "Government", 3, date(2025, 11, 28), .3),
    ]
    rng = random.Random(seed)
    ticks, prices, indices = [], [12000, 16000, 10500, 10000, 10000, 9700], [100.] * 6
    day = start
    while day <= end:
        if day.weekday() < 5:
            common = rng.gauss(.00025, .009)
            for k, inst in enumerate(instruments):
                if inst.maturity and day > inst.maturity:
                    continue
                change = (common + rng.gauss(0, .006) if k < 3 else rng.gauss(.00002, .0009))
                if day == date(2024, 8, 5) and k < 3:
                    change -= .12
                previous = prices[k]
                prices[k] = max(100, round(previous * (1 + change)))
                if day == inst.maturity:
                    prices[k] = inst.face
                # Demo fixed-income marks are dirty. Coupons paid on last business day of June/Dec.
                coupon = coupon_due(inst, day)
                if coupon:
                    prices[k] -= coupon
                indices[k] *= (prices[k] + coupon) / previous
                ticks.append(Tick(inst.symbol, day, day, day, prices[k], total_return_index=round(indices[k], 8)))
        day += timedelta(days=1)
    return Market(instruments, ticks)


def coupon_due(inst, day):
    next_day = day + timedelta(days=1)
    while next_day.weekday() >= 5:
        next_day += timedelta(days=1)
    if (not inst.maturity or day <= inst.maturity) and day.month in (6, 12) and day.month != next_day.month:
        return round(inst.face * inst.coupon_bps / 20000)
    return 0
