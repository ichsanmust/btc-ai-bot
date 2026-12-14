from bot.timeutil import fmt_wib, next_boundary, wib_day_start


def test_wib_day_start():
    assert wib_day_start(1797267599) == 1797181200
    assert wib_day_start(1797267600) == 1797267600


def test_next_boundary():
    assert next_boundary(3600 * 10 + 1, 3600) == 3600 * 11 + 5


def test_fmt_wib():
    assert fmt_wib(1797267600) == "2026-12-15 00:00:00"
