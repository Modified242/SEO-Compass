"""Astronomical Ephemeris API Client, Meeus Orbital Calculator & Transit-Triggered Auto-Brief Engine.

Capabilities:
1. Queries optional external Ephemeris API (`EPHEMERIS_API_URL` / `EPHEMERIS_API_KEY`) via `AsyncHttpClient`,
   falling back seamlessly to built-in Jean Meeus solar, lunar, and Mercury retrograde calculations.
2. `auto_draft_upcoming_transit_briefs`: detects transits arriving within `transit_auto_brief_days`
   and automatically triggers `brief_generator` to draft & queue Content Briefs onto the Kanban board.
"""

from __future__ import annotations

import math
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Any

from .async_http import AsyncHttpClient, run_async
from .brief_generator import generate_content_brief
from .db import CompassDB
from .env_loader import get_env
from .i18n import t
from .llm_cascade import LLMCascadeClient
from .repo_scanner import evaluate_repo_fit, scan_repository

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

# Major curated Eclipses & Retrograde windows (2026–2027) supplementing Meeus lunation/Mercury mechanics
MAJOR_CELESTIAL_EVENTS: list[tuple[str, str, str, str]] = [
    ("2026-02-17", "Solar Eclipse", "Solar Eclipse in Aquarius", "aquarius solar eclipse"),
    ("2026-02-26", "Planetary Transit", "Mercury Retrograde in Pisces", "mercury retrograde in pisces"),
    ("2026-03-03", "Lunar Eclipse", "Lunar Eclipse in Virgo", "virgo lunar eclipse"),
    ("2026-06-29", "Planetary Transit", "Mercury Retrograde in Cancer", "mercury retrograde in cancer"),
    ("2026-08-12", "Solar Eclipse", "Solar Eclipse in Leo", "leo solar eclipse"),
    ("2026-08-28", "Lunar Eclipse", "Lunar Eclipse in Pisces", "pisces lunar eclipse"),
    ("2026-10-03", "Planetary Transit", "Venus Retrograde in Scorpio", "venus retrograde in scorpio"),
    ("2026-10-24", "Planetary Transit", "Mercury Retrograde in Scorpio", "mercury retrograde in scorpio"),
    ("2027-02-06", "Solar Eclipse", "Solar Eclipse in Aquarius", "aquarius solar eclipse 2027"),
    ("2027-02-09", "Planetary Transit", "Mercury Retrograde in Pisces", "mercury retrograde 2027"),
    ("2027-02-20", "Lunar Eclipse", "Lunar Eclipse in Virgo", "lunar eclipse 2027"),
    ("2027-06-10", "Planetary Transit", "Mercury Retrograde in Cancer", "mercury retrograde in cancer"),
    ("2027-08-02", "Solar Eclipse", "Solar Eclipse in Leo", "solar eclipse 2027"),
    ("2027-10-07", "Planetary Transit", "Mercury Retrograde in Scorpio", "mercury retrograde in scorpio"),
]


def _to_julian_day(dt: datetime) -> float:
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
    jd = _to_julian_day(dt)
    t = (jd - 2451545.0) / 36525.0

    lp = (218.3164477 + 481267.88123421 * t - 0.0015786 * t * t) % 360.0
    d = math.radians((297.8501921 + 445267.1114034 * t - 0.0018819 * t * t) % 360.0)
    m = math.radians((357.5291092 + 35999.0502909 * t - 0.0001536 * t * t) % 360.0)
    mp = math.radians((134.9633964 + 477198.8675055 * t + 0.0087414 * t * t) % 360.0)
    f = math.radians((93.2720950 + 483202.0175233 * t - 0.0036539 * t * t) % 360.0)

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


def mercury_geocentric_longitude_deg(dt: datetime) -> float:
    """Approximate geocentric ecliptic longitude of Mercury to detect Retrograde / Direct stations."""
    jd = _to_julian_day(dt)
    d = jd - 2451543.5
    # Heliocentric Earth
    w_e = math.radians((282.9404 + 4.70935e-5 * d) % 360.0)
    e_e = 0.016709 - 1.151e-9 * d
    m_e = math.radians((356.0470 + 0.9856002585 * d) % 360.0)
    e_anom_e = m_e + e_e * math.sin(m_e) * (1.0 + e_e * math.cos(m_e))
    xv_e = math.cos(e_anom_e) - e_e
    yv_e = math.sqrt(1.0 - e_e * e_e) * math.sin(e_anom_e)
    v_e = math.atan2(yv_e, xv_e)
    r_e = math.hypot(xv_e, yv_e)
    xe = r_e * math.cos(v_e + w_e)
    ye = r_e * math.sin(v_e + w_e)

    # Heliocentric Mercury
    n_m = math.radians((48.3313 + 3.24587e-5 * d) % 360.0)
    i_m = math.radians(7.0047 + 5.0e-8 * d)
    w_m = math.radians((29.1241 + 1.01444e-5 * d) % 360.0)
    a_m = 0.387098
    e_m = 0.205635 + 5.59e-10 * d
    m_m = math.radians((168.6562 + 4.0923344368 * d) % 360.0)
    e_anom_m = m_m + e_m * math.sin(m_m) * (1.0 + e_m * math.cos(m_m))
    for _ in range(4):
        e_anom_m = e_anom_m - (e_anom_m - e_m * math.sin(e_anom_m) - m_m) / (1.0 - e_m * math.cos(e_anom_m))
    xv_m = a_m * (math.cos(e_anom_m) - e_m)
    yv_m = a_m * (math.sqrt(1.0 - e_m * e_m) * math.sin(e_anom_m))
    v_m = math.atan2(yv_m, xv_m)
    r_m = math.hypot(xv_m, yv_m)
    xh = r_m * (math.cos(n_m) * math.cos(v_m + w_m) - math.sin(n_m) * math.sin(v_m + w_m) * math.cos(i_m))
    yh = r_m * (math.sin(n_m) * math.cos(v_m + w_m) + math.cos(n_m) * math.sin(v_m + w_m) * math.cos(i_m))

    xg = xh - xe
    yg = yh - ye
    return math.degrees(math.atan2(yg, xg)) % 360.0


def _elongation_signed(dt: datetime, target_deg: float) -> float:
    diff = (lunar_longitude_deg(dt) - solar_longitude_deg(dt) - target_deg) % 360.0
    return diff - 360.0 if diff >= 180.0 else diff


def _solar_diff_signed(dt: datetime, target_deg: float) -> float:
    diff = (solar_longitude_deg(dt) - target_deg) % 360.0
    return diff - 360.0 if diff >= 180.0 else diff


def _bisect_crossing(fn: Any, t0: datetime, t1: datetime, target_deg: float, iterations: int = 24) -> datetime:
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


async def _fetch_external_ephemeris_events_async(
    start_dt: datetime, days_ahead: int
) -> list[dict[str, Any]] | None:
    """Optional external Ephemeris API integration configured via `EPHEMERIS_API_URL` in `.env`."""
    api_url = get_env("EPHEMERIS_API_URL")
    if not api_url:
        return None
    api_key = get_env("EPHEMERIS_API_KEY")
    qs = urllib.parse.urlencode(
        {
            "start": start_dt.strftime("%Y-%m-%d"),
            "days": str(days_ahead),
        }
    )
    headers: dict[str, str] = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        async with AsyncHttpClient(concurrency=2, default_timeout=5.0) as http:
            resp = await http.get(f"{api_url.rstrip('?')}&{qs}" if "?" in api_url else f"{api_url}?{qs}", headers=headers)
            data = resp.json()
            if isinstance(data, dict) and isinstance(data.get("events"), list):
                return list(data["events"])
    except Exception:
        return None
    return None


async def get_upcoming_celestial_events_async(
    start_dt: datetime | None = None,
    days_ahead: int = 75,
) -> list[dict[str, Any]]:
    """Fetch upcoming New Moons, Full Moons, Season Ingresses & Mercury Stations (API or Meeus)."""
    base = (start_dt or datetime.now(timezone.utc)).astimezone(timezone.utc)
    ext_events = await _fetch_external_ephemeris_events_async(base, days_ahead)
    if ext_events:
        return ext_events

    start_anchor = base.replace(hour=0, minute=0, second=0, microsecond=0)
    events: list[dict[str, Any]] = []

    step = timedelta(hours=6)
    total_steps = int((days_ahead * 24) / 6)

    prev_t = start_anchor
    prev_new = _elongation_signed(prev_t, 0.0)
    prev_full = _elongation_signed(prev_t, 180.0)
    prev_sun_sign_idx = int(solar_longitude_deg(prev_t) // 30) % 12
    prev_merc_lon = mercury_geocentric_longitude_deg(prev_t)
    prev_merc_vel: float | None = None

    for i in range(1, total_steps + 1):
        cur_t = start_anchor + step * i

        # 1. New Moon
        cur_new = _elongation_signed(cur_t, 0.0)
        if prev_new < 0 <= cur_new and abs(cur_new - prev_new) < 90.0:
            exact = _bisect_crossing(_elongation_signed, prev_t, cur_t, 0.0)
            sign, deg = longitude_to_zodiac(lunar_longitude_deg(exact))
            events.append(_format_lunar_event("New Moon", exact, sign, deg, base))

        # 2. Full Moon
        cur_full = _elongation_signed(cur_t, 180.0)
        if prev_full < 0 <= cur_full and abs(cur_full - prev_full) < 90.0:
            exact = _bisect_crossing(_elongation_signed, prev_t, cur_t, 180.0)
            sign, deg = longitude_to_zodiac(lunar_longitude_deg(exact))
            events.append(_format_lunar_event("Full Moon", exact, sign, deg, base))

        # 3. Solar Zodiac Season Ingress
        cur_sun_lon = solar_longitude_deg(cur_t)
        cur_sun_sign_idx = int(cur_sun_lon // 30) % 12
        if cur_sun_sign_idx != prev_sun_sign_idx:
            target_lon = float(cur_sun_sign_idx * 30)
            exact = _bisect_crossing(_solar_diff_signed, prev_t, cur_t, target_lon)
            sign_name = ZODIAC_WHEEL[cur_sun_sign_idx]
            events.append(_format_ingress_event(exact, sign_name, base))

        # 4. Mercury Retrograde / Direct Station
        cur_merc_lon = mercury_geocentric_longitude_deg(cur_t)
        merc_delta = (cur_merc_lon - prev_merc_lon + 180.0) % 360.0 - 180.0
        if prev_merc_vel is not None:
            if prev_merc_vel > 0 >= merc_delta:
                sign, deg = longitude_to_zodiac(cur_merc_lon)
                events.append(_format_planet_station("Mercury Retrograde Begins", cur_t, sign, deg, base))
            elif prev_merc_vel < 0 <= merc_delta:
                sign, deg = longitude_to_zodiac(cur_merc_lon)
                events.append(_format_planet_station("Mercury Stations Direct", cur_t, sign, deg, base))

        prev_t = cur_t
        prev_new = cur_new
        prev_full = cur_full
        prev_sun_sign_idx = cur_sun_sign_idx
        prev_merc_lon = cur_merc_lon
        prev_merc_vel = merc_delta

    # 5. Merge curated major eclipses & Venus/Mercury retrograde events inside window
    today_date = base.date()
    for date_iso, ev_type, title, seed in MAJOR_CELESTIAL_EVENTS:
        ev_dt = datetime.strptime(date_iso, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        delta = (ev_dt.date() - today_date).days
        if -5 <= delta <= days_ahead:
            # Skip duplicate Mercury Retrograde if Meeus already calculated a station within ±4 days
            if "mercury retrograde" in title.lower():
                if any(
                    "mercury retrograde" in str(e.get("title", "")).lower()
                    and abs(int(e.get("days_away", 999)) - max(0, delta)) <= 4
                    for e in events
                ):
                    continue
            sign_match = next((s for s in ZODIAC_WHEEL if s.lower() in title.lower()), "Zodiac")
            window_badge, urgency = _urgency_from_days(max(0, delta))
            events.append(
                {
                    "event_type": ev_type,
                    "title": title,
                    "sign": sign_match,
                    "degree": 0,
                    "date": date_iso,
                    "utc_time": f"{date_iso} 00:00 UTC",
                    "timestamp": ev_dt.timestamp(),
                    "days_away": delta,
                    "urgency": urgency if delta >= 0 else "high",
                    "window_badge": window_badge if delta >= 0 else "Active Now",
                    "recommended_seed": seed,
                    "alt_seeds": [
                        f"{seed} meaning",
                        f"how {seed} affects each sign",
                    ],
                }
            )

    events.sort(key=lambda e: float(e["timestamp"]))
    return events


def get_upcoming_celestial_events(
    start_dt: datetime | None = None,
    days_ahead: int = 75,
) -> list[dict[str, Any]]:
    return run_async(get_upcoming_celestial_events_async(start_dt=start_dt, days_ahead=days_ahead))


def _urgency_from_days(days_away: int) -> tuple[str, str]:
    if 0 <= days_away <= 21:
        return "Publish Now (Peak Window)", "high"
    if days_away <= 42:
        return "Early Prep Window", "medium"
    return "Upcoming Horizon", "low"


def _format_lunar_event(kind: str, exact_utc: datetime, sign: str, deg: int, now_utc: datetime) -> dict[str, Any]:
    days_away = max(0, int((exact_utc - now_utc).total_seconds() // 86400))
    month_year = exact_utc.strftime("%B %Y").lower()
    low_kind = kind.lower()
    low_sign = sign.lower()
    window_badge, urgency = _urgency_from_days(days_away)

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
    window_badge, urgency = _urgency_from_days(days_away)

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


def _format_planet_station(label: str, exact_utc: datetime, sign: str, deg: int, now_utc: datetime) -> dict[str, Any]:
    days_away = max(0, int((exact_utc - now_utc).total_seconds() // 86400))
    month_year = exact_utc.strftime("%B %Y").lower()
    low_sign = sign.lower()
    window_badge, urgency = _urgency_from_days(days_away)
    seed = (
        f"mercury retrograde in {low_sign} {month_year}"
        if "Retrograde" in label
        else f"mercury direct in {low_sign} {month_year}"
    )
    return {
        "event_type": "Planetary Transit",
        "title": f"{label} ({deg}° {sign})",
        "sign": sign,
        "degree": deg,
        "date": exact_utc.strftime("%Y-%m-%d"),
        "utc_time": exact_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "timestamp": exact_utc.timestamp(),
        "days_away": days_away,
        "urgency": urgency,
        "window_badge": window_badge,
        "recommended_seed": seed,
        "alt_seeds": [f"how {seed} affects each sign"],
    }


def evaluate_seasonality(
    topic: str,
    upcoming_events: list[dict[str, Any]],
    lang: str = "en",
    now: datetime | None = None,
) -> tuple[int, str]:
    """Compute seasonality demand bonus (0–12 pts) and localized timing badge for any topic."""
    t_low = topic.lower()
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cur_sign = longitude_to_zodiac(solar_longitude_deg(now_utc))[0].lower()

    for ev in upcoming_events:
        days = int(ev.get("days_away", 999))
        seed = str(ev.get("recommended_seed") or "").lower()
        sign = str(ev.get("sign") or "").lower()
        ev_type = str(ev.get("event_type") or "").lower()
        title = str(ev.get("title") or "").lower()

        kws = {seed}
        if sign and sign != "zodiac":
            if "full moon" in ev_type or "full moon" in title:
                kws.add(f"full moon in {sign}")
                kws.add("full moon")
            elif "new moon" in ev_type or "new moon" in title:
                kws.add(f"new moon in {sign}")
                kws.add("new moon")
            elif "season" in ev_type or "season" in title:
                kws.add(f"{sign} season")
            elif "eclipse" in ev_type or "eclipse" in title:
                kws.add(f"{sign} eclipse")
                kws.add("solar eclipse" if "solar" in title else "lunar eclipse")
            elif "retrograde" in title:
                kws.add("venus retrograde" if "venus" in title else "mercury retrograde")

        if (seed and seed in t_low) or any(k and len(k) >= 6 and k in t_low for k in kws):
            if 3 <= days <= 24:
                return 12, t(lang, "season_peak", d=days)
            if -5 <= days < 3:
                return 10, t(lang, "season_now")
            if 24 < days <= 45:
                return 7, t(lang, "season_early", d=days)

    if cur_sign in t_low:
        return 6, t(lang, "season_active", s=cur_sign.title())
    if any(y in t_low for y in ("2026", "2027", "transit", "retrograde", "eclipse", "full moon", "new moon")):
        return 4, t(lang, "season_transit")
    return 0, t(lang, "season_evergreen")


# ---------------- Domain Feature: Transit-Triggered Auto-Brief Automation ----------------

def auto_draft_upcoming_transit_briefs(
    profile: dict[str, Any],
    db: CompassDB,
    start_dt: datetime | None = None,
    window_days: int | None = None,
) -> dict[str, Any]:
    """Detect upcoming transits within `window_days` and auto-draft complete Content Briefs into Kanban."""
    from .article_keywords import build_in_article_recommendations, get_domain_and_repo_concepts
    from .scorer import build_suggested_slug

    lead_days = window_days or int(profile.get("thresholds", {}).get("transit_auto_brief_days", 14))
    events = get_upcoming_celestial_events(start_dt=start_dt, days_ahead=max(21, lead_days + 7))
    due_events = [e for e in events if 0 <= int(e["days_away"]) <= lead_days]

    repo_scan = scan_repository(str(profile.get("repo_path") or ""))
    existing_kanban = db.list_kanban(str(profile["id"]))
    llm_client = LLMCascadeClient(db=db)

    drafted: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    for ev in due_events:
        pk = str(ev["recommended_seed"]).strip().lower()
        fit = evaluate_repo_fit(pk, repo_scan, existing_kanban, profile)
        if fit["status"] in {"already_covered", "in_kanban"}:
            skipped.append({"keyword": pk, "reason": fit["badge"]})
            continue

        angle = fit["angle"]
        slug = build_suggested_slug(pk, angle, profile)
        domain_concepts = get_domain_and_repo_concepts(pk, angle, fit["entities"], repo_scan)
        ak = build_in_article_recommendations(pk, domain_concepts, suggest_rows=[])

        cluster_stub: dict[str, Any] = {
            "primary_keyword": pk,
            "cluster_title": f"{ev['title']} — Auto-Transit Brief",
            "suggested_slug": slug,
            "supporting_keywords": list(ev.get("alt_seeds") or []),
            "question_keywords": [f"how does {pk} affect each zodiac sign?"],
            "intent": "Informational",
            "funnel": "Timely Transit Capture",
            "opportunity_score": 89.0,
            "angle": angle,
            "fingerprint": fit["fingerprint"],
            "repo_badge": fit["badge"],
            "pillar_links": fit["pillar_links"],
            "matched_widgets": fit["matched_widgets"],
            "event_start_date": ev["date"],
            "event_title": ev["title"],
        }

        brief = generate_content_brief(
            cluster=cluster_stub,
            profile=profile,
            article_keywords=ak,
            llm_client=llm_client,
        )

        saved_item = db.upsert_kanban_item(
            str(profile["id"]),
            {
                "primary_keyword": pk,
                "cluster_title": cluster_stub["cluster_title"],
                "angle_key": angle,
                "fingerprint": fit["fingerprint"],
                "status": "planned",
                "suggested_slug": slug,
                "supporting_keywords": cluster_stub["supporting_keywords"],
                "opportunity_score": 89.0,
                "notes": f"[Auto-Transit] Scheduled for {ev['utc_time']} ({ev['days_away']}d away)",
                "brief_markdown": brief["brief_markdown"],
            },
        )
        existing_kanban.append(saved_item)
        drafted.append(
            {
                "event": ev["title"],
                "date": ev["date"],
                "days_away": ev["days_away"],
                "primary_keyword": pk,
                "suggested_slug": slug,
                "kanban_id": saved_item["id"],
                "llm_provider": brief.get("llm_strategy", {}).get("provider_used", "local_deterministic"),
            }
        )

    return {
        "window_days": lead_days,
        "events_checked": len(due_events),
        "drafted_count": len(drafted),
        "drafted": drafted,
        "skipped": skipped,
    }
