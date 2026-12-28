"""
Numbers for the interactive page.

The page used to be a stack of finished sentences, so the payload carried
sentences. A dashboard needs the figures underneath them: every hour of the
week for the chart, each day's range across the models for the tiles, and the
same per place for the MMR map.

Two rules from AGENTS.md shape every structure here:

  * the models are never averaged. A daily figure is [value, lo, hi], where the
    value is the primary model's own number and lo/hi are the extremes across
    all of them - three numbers some model actually produced;
  * a night is named by the dawn it ends in. A place's "low" runs from 18:00
    the evening before to 09:00, and a night already over is null, not zero.

Costs no fetches: everything is read off forecasts the run already holds.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Sequence

from . import fog as fogmod
from .thermal import NIGHT_END_H, NIGHT_START_H, heat_index_c

KMPH = 3.6


def _r(v, n: int = 1):
    return None if v is None else round(v, n)


def _stamps(pf) -> list[datetime | None]:
    out = []
    for ts in pf.times:
        try:
            out.append(datetime.fromisoformat(ts))
        except ValueError:
            out.append(None)
    return out


def _feels(ms) -> list:
    return [heat_index_c(t, r) for t, r in
            zip(ms.get("temperature_2m"), ms.get("relative_humidity_2m"))]


def _gap(ms) -> list:
    return [None if t is None or d is None else max(0.0, t - d) for t, d in
            zip(ms.get("temperature_2m"), ms.get("dew_point_2m"))]


def _kmph(series) -> list:
    return [None if v is None else v * KMPH for v in series]


def _ordered(pf, primary: str) -> list:
    """Primary model first, so index 0 always means the same thing."""
    keys = sorted(pf.models, key=lambda k: k != primary)
    return [pf.models[k] for k in keys]


def _stat(per: list, how, digits: int = 1):
    """[primary, lo, hi] over models; `per` is one value list per model."""
    vals = []
    for series in per:
        good = [v for v in series if v is not None]
        vals.append(how(good) if good else None)
    have = [v for v in vals if v is not None]
    if not have:
        return None
    main = vals[0] if vals[0] is not None else have[0]
    return [_r(main, digits), _r(min(have), digits), _r(max(have), digits)]


def hours(pf, days: Sequence[date], primary: str, aq: dict | None = None) -> dict:
    """Every hour of the window, one series per model."""
    stamps = _stamps(pf)
    want = set(days)
    idx = [i for i, s in enumerate(stamps) if s and s.date() in want]
    if not idx:
        return {}
    models = _ordered(pf, primary)

    def cut(series, n=1):
        return [_r(series[i], n) if i < len(series) else None for i in idx]

    pm = {}
    if aq:
        pm = dict(zip(aq.get("time", []), aq.get("pm2_5") or []))
    return {
        "start": stamps[idx[0]].isoformat(timespec="minutes"),
        "n": len(idx),
        "models": [m.label for m in models],
        "temp": [cut(m.get("temperature_2m")) for m in models],
        "feels": [cut(_feels(m)) for m in models],
        "rh": [cut(m.get("relative_humidity_2m"), 0) for m in models],
        "gust": [cut(_kmph(m.get("wind_gusts_10m")), 0) for m in models],
        "gap": [cut(_gap(m)) for m in models],
        "rain": [cut(m.get("precipitation")) for m in models],
        "pm25": [_r(pm.get(pf.times[i]), 0) for i in idx],
    }


def _day_block(pf, stamps, day: date, primary: str) -> dict:
    idx = [i for i, s in enumerate(stamps) if s and s.date() == day]
    models = _ordered(pf, primary)

    def take(series):
        return [series[i] for i in idx if i < len(series)]

    return {
        "max": _stat([take(m.get("temperature_2m")) for m in models], max),
        "min": _stat([take(m.get("temperature_2m")) for m in models], min),
        "feels": _stat([take(_feels(m)) for m in models], max),
        "gust": _stat([take(_kmph(m.get("wind_gusts_10m"))) for m in models],
                      max, 0),
        "rain": _stat([take(m.get("precipitation")) for m in models], sum),
        "peak": _stat([take(m.get("precipitation")) for m in models], max),
        "rhMin": _stat([take(m.get("relative_humidity_2m")) for m in models],
                       min, 0),
        "rhMax": _stat([take(m.get("relative_humidity_2m")) for m in models],
                       max, 0),
    }


def day_labels(days: Sequence[date]) -> list[dict]:
    return [{"iso": d.isoformat(), "dow": f"{d:%a}", "date": f"{d.day} {d:%b}",
             "long": f"{d:%A} {d.day} {d:%B}"} for d in days]


def build_daily(pf, days: Sequence[date], primary: str,
                aq: dict | None = None) -> dict:
    stamps = _stamps(pf)
    rows = day_labels(days)
    for row, d in zip(rows, days):
        row.update(_day_block(pf, stamps, d, primary))
    return {"days": rows, "hours": hours(pf, days, primary, aq)}


def build_places(forecasts: dict, days: Sequence[date], sites_by_key: dict,
                 primary: str, now: datetime | None = None,
                 home: str = "") -> dict:
    """Each place, each day - what the MMR map and ranking are drawn from."""
    out = []
    for key, pf in (forecasts or {}).items():
        site = sites_by_key.get(key)
        if site is None or not getattr(pf, "models", None):
            continue
        stamps = _stamps(pf)
        models = _ordered(pf, primary)
        cells = []
        for d in days:
            b = _day_block(pf, stamps, d, primary)
            end = datetime(d.year, d.month, d.day, NIGHT_END_H)
            start = end - timedelta(hours=24 - NIGHT_START_H + NIGHT_END_H)
            low = None
            if now is None or now < end:
                night = [i for i, s in enumerate(stamps)
                         if s and start <= s <= end]
                low = _stat([[m.get("temperature_2m")[i] for i in night
                              if i < len(m.get("temperature_2m"))]
                             for m in models], min)
            cells.append({"high": b["max"], "low": low, "feels": b["feels"],
                          "gust": b["gust"], "rain": b["rain"],
                          "fog": fogmod.assess_morning(pf, d).level})
        out.append({
            "key": key, "name": site.name.replace("Navi Mumbai - ", "")
                                         .replace("Mumbai - ", ""),
            "zone": site.zone, "lat": site.lat, "lon": site.lon,
            "elev": (round(pf.elevation_m)
                     if getattr(pf, "elevation_m", None) is not None else None),
            "home": key == home, "days": cells,
        })
    return {"days": day_labels(days), "places": out}
