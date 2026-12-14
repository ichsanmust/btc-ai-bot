from datetime import datetime, timezone

WIB_OFFSET = 7 * 3600


def wib_day_start(ts: int) -> int:
    """Unix start of the WIB (UTC+7) day containing ts."""
    return ((ts + WIB_OFFSET) // 86400) * 86400 - WIB_OFFSET


def next_boundary(now: int, step: int, delay: int = 5) -> int:
    """Next multiple of step after now, plus delay seconds."""
    return (now // step + 1) * step + delay


def fmt_wib(ts: int) -> str:
    return datetime.fromtimestamp(ts + WIB_OFFSET, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
