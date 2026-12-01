"""Zero-Dependency Astronomical Celestial Event Radar (Jean Meeus Ephemeris).

Calculates upcoming New Moons, Full Moons, and Solar Zodiac Season Ingresses using
pure orbital trigonometry (no external C libraries or paid APIs required), then
generates timely seasonal SEO seed keywords weeks BEFORE search volume peaks.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any

ZODIAC_WHEEL = [
    "Aries",
    "Taurus",
    "Gemini",
    "Cancer",
    "Leo",
    "Virgo",
    "Libra",
    "Scorpio",
    "Sagittarius",
    "Capricorn",
    "Aquarius",
    "Pisces",
]


def _to_julian_day(dt: datetime) -> float:
    """Convert UTC datetime to Julian Ephemeris Day (JD)."""
    utc = dt.astimezone(timezone.utc)
    y = utc.year
    m = utc.month
    d = utc.day + (utc.hour + utc.minute / 60.0 + utc.second / 3600.0) / 24.0
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + (a // 4)
    return math.floor(365.25 * (y + 4716)) + math.floor(30.6001 * (m + 1)) + d + b - 1524.5


def solar_longitude_deg(dt: datetime) -> float:
    """Apparent geocentric solar ecliptic longitude in degrees [0, 360) (Meeus Ch. 25, <0.02 deg error)."""
    jd = _to_julian_day(dt)
    t = (jd - 2451545.0) / 36525.0
    l0 = (280.46646 + 36000.76983 * t + 0.0003032 * t * t) % 360.0
    m = math.radians((357.52911 + 35999.05029 * t - 0.0001537 * t * t) % 360.0)
    c = (
        (1.914602 - 0.004817 * t - 0.000014 * t * t) * math.sin(m)
        + (0.019993 - 0.000101 * t) * math.sin(2 * m)
        + 0.000289 * math.sin(3 * m)
    )
    true_long = l0 + c
    omega = math.radians(125.04 - 1934.136 * t)
    apparent = true_long - 0.00569 - 0.00478 * math.sin(omega)
    return apparent % 360.0


def lunar_longitude_deg(dt: datetime) -> float:
    """Geocentric lunar ecliptic longitude in degrees [0, 360) (Meeus Ch. 47 principal terms)."""
    jd = _to_julian_day(dt)
    t = (jd - 2451545.0) / 36525.0

    lp = (218.3164477 + 481267.88123421 * t - 0.0015786 * t * t) % 360.0
    d = math.radians((297.8501921 + 445267.1114034 * t - 0.0018819 * t * t) % 360.0)
    m = math.radians((357.5291092 + 35999.0502909 * t - 0.0001536 * t * t) % 360.0)
    mp = math.radians((134.9633964 + 477198.8675055 * t + 0.0087414 * t * t) % 360.0)
    f = math.radians((93.2720950 + 483202.0175233 * t - 0.0036539 * t * t) % 360.0)

    # Principal periodic longitude perturbations (degrees)
    corr = (
        6.288774 * math.sin(mp)
        + 1.274027 * math.sin(2 * d - mp)
        + 0.658314 * math.sin(2 * d)
        + 0.213618 * math.sin(2 * mp)
        - 0.185116 * math.sin(m)
        - 0.114332 * math.sin(2 * f)
        + 0.058793 * math.sin(2 * d - 2 * mp)
        + 0.057066 * math.sin(2 * d - m - mp)
        + 0.053322 * math.sin(2 * d + mp)
        + 0.045758 * math.sin(2 * d - m)
        - 0.040923 * math.sin(m - mp)
        - 0.034720 * math.sin(d)
        - 0.030383 * math.sin(m + mp)
        + 0.015327 * math.sin(2 * d - 2 * f)
    )
    return (lp + corr) % 360.0


def _elongation_signed(dt: datetime, target_deg: float) -> float:
    """Signed angular difference (Moon - Sun - target) in [-180, +180)."""
    diff = (lunar_longitude_deg(dt) - solar_longitude_deg(dt) - target_deg) % 360.0
    return diff - 360.0 if diff >= 180.0 else diff


def _solar_diff_signed(dt: datetime, target_deg: float) -> float:
    diff = (solar_longitude_deg(dt) - target_deg) % 360.0
    return diff - 360.0 if diff >= 180.0 else diff


def _bisect_crossing(fn, t0: datetime, t1: datetime, target_deg: float, iterations: int = 24) -> datetime:
    a, b = t0, t1
    fa = fn(a, target_deg)
    for _ in range(iterations):
        mid = a + (b - a) / 2
        fm = fn(mid, target_deg)
        if fa * fm <= 0:
            b = mid
        else:
            a = mid
            fa = fm
    return a + (b - a) / 2


def longitude_to_zodiac(lon_deg: float) -> tuple[str, int]:
    idx = int((lon_deg % 360.0) // 30) % 12
    deg_in_sign = int(round((lon_deg % 30.0))) % 30
    return ZODIAC_WHEEL[idx], deg_in_sign


def get_upcoming_celestial_events(
    start_dt: datetime | None = None,
    days_ahead: int = 75,
) -> list[dict[str, Any]]:
    """Compute upcoming New Moons, Full Moons, and Zodiac Season Ingresses with SEO seed prompts."""
    base = (start_dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    start_anchor = base.replace(hour=0, minute=0, second=0, microsecond=0)
    events: list[dict[str, Any]] = []

    step = timedelta(hours=6)
    total_steps = int((days_ahead * 24) / 6)

    prev_t = start_anchor
    prev_new = _elongation_signed(prev_t, 0.0)
    prev_full = _elongation_signed(prev_t, 180.0)
    prev_sun_sign_idx = int(solar_longitude_deg(prev_t) // 30) % 12

    for i in range(1, total_steps + 1):
        cur_t = start_anchor + step * i

        # 1. Check New Moon crossing (- -> + near 0)
        cur_new = _elongation_signed(cur_t, 0.0)
        if prev_new < 0 <= cur_new and abs(cur_new - prev_new) < 90.0:
            exact = _bisect_crossing(_elongation_signed, prev_t, cur_t, 0.0)
            sign, deg = longitude_to_zodiac(lunar_longitude_deg(exact))
            events.append(_format_lunar_event("New Moon", exact, sign, deg, base))

        # 2. Check Full Moon crossing (- -> + near 0 for 180 deg target)
        cur_full = _elongation_signed(cur_t, 180.0)
        if prev_full < 0 <= cur_full and abs(cur_full - prev_full) < 90.0:
            exact = _bisect_crossing(_elongation_signed, prev_t, cur_t, 180.0)
            sign, deg = longitude_to_zodiac(lunar_longitude_deg(exact))
            events.append(_format_lunar_event("Full Moon", exact, sign, deg, base))

        # 3. Check Solar Zodiac Season Ingress (every 30 deg boundary)
        cur_sun_lon = solar_longitude_deg(cur_t)
        cur_sun_sign_idx = int(cur_sun_lon // 30) % 12
        if cur_sun_sign_idx != prev_sun_sign_idx:
            target_lon = float(cur_sun_sign_idx * 30)
            exact = _bisect_crossing(_solar_diff_signed, prev_t, cur_t, target_lon)
            sign_name = ZODIAC_WHEEL[cur_sun_sign_idx]
            events.append(_format_ingress_event(exact, sign_name, base))

        prev_t = cur_t
        prev_new = cur_new
        prev_full = cur_full
        prev_sun_sign_idx = cur_sun_sign_idx

    events.sort(key=lambda e: e["timestamp"])
    return events


def _format_lunar_event(kind: str, exact_utc: datetime, sign: str, deg: int, now_utc: datetime) -> dict[str, Any]:
    days_away = max(0, int((exact_utc - now_utc).total_seconds() // 86400))
    month_year = exact_utc.strftime("%B %Y").lower()
    low_kind = kind.lower()
    low_sign = sign.lower()

    if 0 <= days_away <= 21:
        window_badge = "Publish Now (Peak Window)"
        urgency = "high"
    elif days_away <= 42:
        window_badge = "Early Prep Window"
        urgency = "medium"
    else:
        window_badge = "Upcoming Horizon"
        urgency = "low"

    return {
        "event_type": kind,
        "title": f"{kind} in {sign} ({deg}° {sign})",
        "sign": sign,
        "degree": deg,
        "date": exact_utc.strftime("%Y-%m-%d"),
        "utc_time": exact_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "timestamp": exact_utc.timestamp(),
        "days_away": days_away,
        "urgency": urgency,
        "window_badge": window_badge,
        "recommended_seed": f"{low_kind} in {low_sign} {month_year}",
        "alt_seeds": [
            f"{low_sign} {low_kind} meaning",
            f"{low_kind} in {low_sign} tarot spread",
            f"how {low_kind} in {low_sign} affects each sign",
        ],
    }


def _format_ingress_event(exact_utc: datetime, sign: str, now_utc: datetime) -> dict[str, Any]:
    days_away = max(0, int((exact_utc - now_utc).total_seconds() // 86400))
    year = exact_utc.year
    low_sign = sign.lower()

    if 0 <= days_away <= 21:
        window_badge = "Publish Now (Peak Window)"
        urgency = "high"
    elif days_away <= 42:
        window_badge = "Early Prep Window"
        urgency = "medium"
    else:
        window_badge = "Upcoming Horizon"
        urgency = "low"

    extra = ""
    if sign == "Capricorn":
        extra = " / Winter Solstice"
    elif sign == "Aries":
        extra = " / Spring Equinox"
    elif sign == "Cancer":
        extra = " / Summer Solstice"
    elif sign == "Libra":
        extra = " / Autumn Equinox"

    return {
        "event_type": "Season Ingress",
        "title": f"{sign} Season Begins{extra}",
        "sign": sign,
        "degree": 0,
        "date": exact_utc.strftime("%Y-%m-%d"),
        "utc_time": exact_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "timestamp": exact_utc.timestamp(),
        "days_away": days_away,
        "urgency": urgency,
        "window_badge": window_badge,
        "recommended_seed": f"{low_sign} season {year}",
        "alt_seeds": [
            f"{low_sign} season meaning",
            f"{low_sign} tarot card",
            f"{low_sign} compatibility chart",
        ],
    }
