from __future__ import annotations
from datetime import datetime, time, timedelta
from typing import Optional, Tuple
from django.utils import timezone


def _parse_simple_range(s: str) -> Optional[Tuple[time, time]]:
    """
    Very small helper to parse formats like:
      "08:00-22:00"
      "Mo-Su 08:00-22:00"
      "Mo-Su 09:30-18:00"
    Returns (start_time, end_time) or None if not recognized.
    """
    s = s.strip()
    if not s:
        return None
    if s.lower() in {"24/7", "24-7", "always"}:
        return (time(0, 0), time(23, 59, 59))
    # Remove day prefixes like "Mo-Su", "Mon-Sun", etc. naive strip
    parts = s.split()
    if len(parts) == 2 and "-" in parts[1]:
        rng = parts[1]
    elif "-" in parts[0] and len(parts) == 1:
        rng = parts[0]
    else:
        return None
    try:
        start_s, end_s = rng.split("-", 1)
        h1, m1 = [int(x) for x in start_s.split(":")]
        h2, m2 = [int(x) for x in end_s.split(":")]
        return (time(h1, m1), time(h2, m2))
    except Exception:
        return None


def compute_open_status(opening_hours_raw: str, now: Optional[datetime] = None):
    """
    Returns dict: { "open_now": bool|None, "next_change_iso": str|None }
    None values mean 'unknown'.
    This is intentionally simple for week-1; we can plug a full OSM opening_hours
    parser later without changing the API.
    """
    if now is None:
        now = timezone.localtime()

    if not opening_hours_raw:
        return {"open_now": None, "next_change_iso": None}

    rng = _parse_simple_range(opening_hours_raw)
    if rng is None:
        # Unknown format; treat as unknown
        return {"open_now": None, "next_change_iso": None}

    start_t, end_t = rng
    now_t = now.time()

    # Handle overnight like 22:00-02:00
    if start_t <= end_t:
        open_now = start_t <= now_t <= end_t
        if open_now:
            next_change = now.replace(
                hour=end_t.hour, minute=end_t.minute, second=0, microsecond=0
            )
        else:
            # next change is opening today (if still ahead) else tomorrow
            candidate = now.replace(
                hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0
            )
            if candidate <= now:
                candidate = candidate + timedelta(days=1)
            next_change = candidate
    else:
        # overnight window
        open_now = (now_t >= start_t) or (now_t <= end_t)
        if open_now:
            # closes at end_t (could be next day)
            candidate = now.replace(
                hour=end_t.hour, minute=end_t.minute, second=0, microsecond=0
            )
            if candidate <= now:
                candidate = candidate + timedelta(days=1)
            next_change = candidate
        else:
            # opens at start_t (today if ahead, else tomorrow)
            candidate = now.replace(
                hour=start_t.hour, minute=start_t.minute, second=0, microsecond=0
            )
            if candidate <= now:
                candidate = candidate + timedelta(days=1)
            next_change = candidate

    return {
        "open_now": open_now,
        "next_change_iso": next_change.isoformat(),
    }
