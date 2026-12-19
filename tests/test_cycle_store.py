import pytest
from sqlalchemy.exc import IntegrityError

from bot.models import MarketCandle

T = 1_700_000_000


def _row(interval, t=T):
    return MarketCandle(interval=interval, time=t, open=1.0, high=2.0, low=0.5, close=1.5, volume=10.0)


def test_market_candle_roundtrip(session):
    session.add_all([_row("1d"), _row("1h")])
    session.commit()
    assert session.query(MarketCandle).count() == 2
    session.add(_row("1d"))
    with pytest.raises(IntegrityError):
        session.commit()
