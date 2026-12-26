"""Datetime format shared by old and new Discord webhook workers."""

from datetime import datetime, timedelta, timezone

_PARTS = ("year", "month", "day", "hour", "minute", "second", "microsecond")


def encode_datetime(value):
    """Keep the original queue format during rolling upgrades."""
    if not isinstance(value, datetime):
        raise TypeError(f"Unsupported webhook value: {type(value).__name__}")
    offset = value.utcoffset()
    return {
        "__type__": "datetime",
        "tz": [value.tzname(), offset.total_seconds() if offset else None],
        **{key: getattr(value, key) for key in _PARTS},
    }


def decode_datetime(data):
    """Restore embed timestamps, including UTC and naive legacy messages."""
    if data.get("__type__") != "datetime":
        return data
    name, seconds = data["tz"]
    zone = timezone(timedelta(seconds=seconds or 0), name) if name else None
    return datetime(*(data[key] for key in _PARTS), tzinfo=zone)
