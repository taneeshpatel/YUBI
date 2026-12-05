"""All amounts/prices are integer INR paise. Rates and weights are fractions."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date
from enum import StrEnum


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      default=lambda x: asdict(x) if is_dataclass(x) else x.isoformat())


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Kind(StrEnum):
    EQUITY = "equity"
    ETF = "etf"
    FUND = "fund"
    GSEC = "gsec"
    BOND = "bond"
    BILL = "bill"


@dataclass(frozen=True)
class Instrument:
    symbol: str
    kind: Kind
    issuer: str
    sector: str
    rating: int = 0  # 3 AAA or sovereign, 2 AA, 1 A, 0 unrated
    maturity: date | None = None
    duration: float = 0
    coupon_bps: int = 0
    face: int = 10000
    lot: int = 1
    equity_fraction: float = 0
    # For funds/ETFs all sector and issuer look-through weights must be supplied.
    sectors: tuple[tuple[str, float], ...] = ()
    issuers: tuple[tuple[str, float], ...] = ()

    def __post_init__(self):
        if not self.symbol or self.lot < 1 or self.face < 1 or not 0 <= self.equity_fraction <= 1:
            raise ValueError("invalid instrument terms")
        for weights in (self.sectors, self.issuers):
            if self.kind in (Kind.ETF, Kind.FUND) or weights:
                if abs(sum(w for _, w in weights) - 1) > 1e-9 or any(w <= 0 for _, w in weights):
                    raise ValueError("incomplete look-through weights")


@dataclass(frozen=True)
class Proposal:
    account: str
    version: int
    policy: int
    symbol: str
    quantity: int  # signed whole units
    decided: date
    expires: date
    snapshot: str
    risk_hash: str
    event: str

    def __post_init__(self):
        if not self.account or type(self.quantity) is not int or not self.quantity or self.expires <= self.decided:
            raise ValueError("invalid order")
        if not all((self.snapshot, self.event, self.risk_hash)):
            raise ValueError("missing evidence")

    @property
    def id(self):
        return digest(self)


def fee(value):
    """5 bps, rounded up to one paise."""
    return (abs(value) * 5 + 9999) // 10000
