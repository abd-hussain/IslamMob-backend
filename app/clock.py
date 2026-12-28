"""One clock and one way to write a time: UTC, such as 2026-12-28T12:00:00Z. Such texts sort by time."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")
