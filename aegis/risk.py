import math
import random
from dataclasses import dataclass
from functools import lru_cache
from statistics import fmean, stdev

from .domain import Kind
from .intelligence import returns


@dataclass(frozen=True)
class RiskReport:
    market: str
    account: str
    horizon_days: int
    volatility: float
    var95: float
    cvar95: float
    drawdown: float
    scenarios: dict
    goal_probability: float
    paths: int


@lru_cache(maxsize=1024)
def block_samples(n, months, paths):
    rng = random.Random(1307)
    return tuple(tuple(rng.randrange(n) for _ in range(months)) for _ in range(paths))


def assess(state, m, snap, instruments, paths=96):
    nav = state.value(snap.prices)
    if nav == 0 and not any(state.positions.values()) and paths > 0:
        return RiskReport(snap.id,m.account,max(0,(m.end-snap.day).days),0.,0.,0.,0.,
                          dict(equity_crash=0.,rate_up_200bp=0.,credit_default=0.,liquidity=0.),0.,paths)
    if nav <= 0 or paths < 1:
        raise ValueError("invalid risk inputs")
    weights = {k:q*snap.ticks[k].price/nav for k,q in state.positions.items() if q}
    remaining = max(0,(m.end-snap.day).days)
    shocks = {"equity_crash":0., "rate_up_200bp":0., "credit_default":0., "liquidity":0.}
    series = {}
    for k,w in weights.items():
        i = instruments[k]
        if snap.ticks[k].observed != snap.day or len(snap.history[k]) < 11:
            raise ValueError("missing fresh risk history")
        series[k] = returns(snap.history[k][-64:])
        shocks["equity_crash"] += .35*w*(1 if i.kind == Kind.EQUITY else i.equity_fraction)
        shocks["rate_up_200bp"] += max(0,.02*i.duration-.0002*i.duration**2)*w
        shocks["credit_default"] += (.60 if i.kind == Kind.BOND else 0)*w
        shocks["liquidity"] += (.08 if i.kind == Kind.BOND else .015)*w
    n = min((len(x) for x in series.values()), default=21)
    daily = [sum(weights[k]*v[t] for k,v in series.items()) for t in range(-n,0)]
    ordered = sorted(daily)
    tail = ordered[:max(1,math.ceil(.05*n))]
    peak, level, drawdown = 1.,1.,0.
    prefix = [0.]
    for r in daily:
        level *= 1+r
        peak = max(peak,level)
        drawdown = max(drawdown,1-level/peak)
        prefix.append(prefix[-1]+math.log1p(r))
    # Resample aligned portfolio return blocks to preserve within-block dependence.
    width = min(21,n)
    blocks = [prefix[i+width]-prefix[i] for i in range(n-width+1)]
    days = remaining*252/365.25
    count = max(1,math.ceil(days/width))
    target = m.capital*(1+m.target)**((m.end-m.start).days/365.25)
    hurdle = math.log(target/nav)
    wins = sum(sum(blocks[i] for i in row)*days/(count*width) >= hurdle
               for row in block_samples(len(blocks),count,paths))
    return RiskReport(snap.id,m.account,remaining,stdev(daily)*math.sqrt(252),max(0,-tail[-1]),
                      max(0,-fmean(tail)),drawdown,shocks,wins/paths,paths)


def shrinkage_cov(history_map, symbols, window=63, shrinkage=0.25):
    """Ledoit-Wolf-style constant-diagonal shrinkage covariance matrix."""
    cols = []
    for s in symbols:
        r = returns(history_map[s][-(window + 1):])
        if len(r) < 10:
            return None
        cols.append(r)
    n = min(len(c) for c in cols)
    aligned = [[c[i] for c in cols] for i in range(-n, 0)]
    means = [fmean(aligned[t][j] for t in range(n)) for j in range(len(cols))]
    k = len(cols)
    cov = [[0.0] * k for _ in range(k)]
    for i in range(k):
        for j in range(k):
            s = sum((aligned[t][i] - means[i]) * (aligned[t][j] - means[j]) for t in range(n)) / max(1, n - 1)
            cov[i][j] = s * (1.0 - shrinkage) + (shrinkage * s if i == j else 0.0)
    return cov


def var_backtest(snaps, symbol="INDEX", window=63):
    """Evaluate 95% historical VaR exceedance rate against out-of-sample daily returns."""
    exceedances, total = 0, 0
    for idx in range(window + 1, len(snaps)):
        hist = snaps[idx - 1].history.get(symbol, ())
        r = returns(hist[-(window + 1):])
        if len(r) < 20 or not snaps[idx].history.get(symbol):
            continue
        ordered = sorted(r)
        var95 = max(0.0, -ordered[max(0, math.ceil(0.05 * len(ordered)) - 1)])
        realized = snaps[idx].history[symbol][-1] / hist[-1] - 1.0
        total += 1
        if -realized > var95:
            exceedances += 1
    rate = exceedances / total if total else 0.0
    return {"observations": total, "exceedances": exceedances, "exceedance_rate": round(rate, 4), "nominal_alpha": 0.05}
