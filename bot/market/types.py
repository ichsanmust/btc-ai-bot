from dataclasses import dataclass


@dataclass(frozen=True)
class Candle:
    time: int  # waktu buka, unix detik UTC
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Ticker:
    price: float
    fair_price: float
    funding_rate: float
    hold_vol: float
    ts: int


@dataclass(frozen=True)
class Funding:
    rate: float
    next_settle_ts: int
