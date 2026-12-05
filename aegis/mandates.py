from dataclasses import asdict, dataclass
from datetime import date, timedelta
from math import isfinite

from .domain import Kind


@dataclass(frozen=True)
class Mandate:
    account: str
    capital: int
    target: float
    tolerance: str
    horizon: int  # months
    start: date
    end: date
    equity_cap: float
    issuer_cap: float
    sector_cap: float
    cash_floor: float
    min_rating: int
    loss_capacity: float
    allowed: tuple
    version: int
    feasible: bool
    reason: str


def planning_ceiling(liquidity, equity_cap, assets):
    return (1 - liquidity) * .075 + (equity_cap * .07 if any(k in assets for k in ("equity","fund","etf")) else 0)


def compile_mandate(account, capital, target, tolerance, horizon, start, *, liquidity=.1,
                    capacity=.3, confirmed=False, allowed=None, version=1):
    if not confirmed or not account or type(capital) is not int or not 100 <= capital <= 10**14:
        raise ValueError("confirmation and valid capital in paise required")
    if tolerance not in ("low", "balanced", "high") or type(horizon) is not int or not 1 <= horizon <= 480:
        raise ValueError("invalid tolerance or horizon")
    if not all(isfinite(x) for x in (target, liquidity, capacity)) or not (0 <= target <= 1 and 0 <= liquidity <= 1 and 0 < capacity <= 1):
        raise ValueError("invalid target, liquidity or capacity")
    eq = min({"low":.18, "balanced":.5, "high":.78}[tolerance], capacity / .4, 1 - liquidity)
    if horizon <= 12:
        eq = min(eq, .15)
    assets = tuple(Kind(k).value for k in (Kind if allowed is None else allowed))
    # Illustrative policy planning ceiling. Historical frontier needs approved return data.
    ceiling = planning_ceiling(liquidity, eq, assets)
    feasible = target <= ceiling and bool(assets)
    import calendar
    y, m = divmod(start.year * 12 + start.month - 1 + horizon, 12)
    end = date(y, m + 1, min(start.day, calendar.monthrange(y, m + 1)[1]))
    return Mandate(account, capital, target, tolerance, horizon, start, end, eq, .42, .55,
                   liquidity, 3 if tolerance == "low" else 2, capacity, assets, version, feasible,
                   "confirmed" if feasible else "target outside illustrative planning range or empty universe")


def profiles(n=50):
    for i in range(n):
        yield compile_mandate(f"AC-{i+1:03}", (150000+i*3100)*100, .22 if i % 17 == 0 else .045+i%5*.005,
                              ("low","balanced","high")[i%3], (6,18,36,60,84)[i%5],
                              date(2024,1,1), liquidity=.08 + i%4*.02, capacity=.10 + i%7*.035,
                              confirmed=True)
