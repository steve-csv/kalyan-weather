"""
Daily rain alert for Kalyan West.

Runs the Guide s15 workflow end to end:
  Step 1  define the forecast (location, valid period, threshold)
  Step 2  observe reality        -> Windy radar/satellite links
  Step 3  diagnose ingredients   -> moisture, lift, instability, organisation
  Step 4  compare models         -> ECMWF vs GFS vs ICON, no averaging
  Step 5  apply terrain and bias -> coast/transition/ghat gradient
  Step 6  verify                 -> logged for later scoring
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta

import html as _html
import re

from . import config as C
from . import (
    dashboard,
    arrivals as arrmod,
    belts as beltmod,
    radar as radarmod,
    rainsource as rsmod,
    recent as recentmod,
    reconcile,
    aqi, fog, nowcast, observed, plain, report, synoptic, systems, thermal,
    upstream, web, wind, withdrawal,
)
from .diagnostics import (
    burst_risk, compass, day_slices, diagnose_day, lift_profile,
    orographic_reading, season_for, set_season_override, window_indices,
)
from .doctrine import assess_confidence, daypart_breakdown, headline
from .notify import notify
from .sources import QuotaExhausted, fetch_ensemble, fetch_point, fetch_sites
from .verify import auto_fill, log_forecast
from .windy import diagnostic_links, model_comparison_links

PRIMARY_MODEL = "ecmwf_ifs025"

# Guide s28.1 four-location laboratory, trimmed to the sites that show the
# coast -> transition -> crest gradient around Kalyan.
GRADIENT_KEYS = ("santacruz", "thane", "kalyan_west", "badlapur",
                 "igatpuri", "matheran", "malshej", "lonavala", "pune")


def _radar_belt(scan, other, belt) -> dict:
    """One belt of the radar card. Uses the same reading as the markdown
    table, so the nearby echo's rate and distance come from the same point
    rather than the heaviest rate paired with the closest distance, and the
    same cross-check against the other radar."""
    chk = radarmod.belt_check(scan, other, belt)
    near = chk["near"]
    return {"name": belt.name, "hereMmH": round(chk["here"], 1),
            "nearMmH": round(near[0], 1) if near else 0.0,
            "nearKm": round(near[1]) if near else None,
            "secondMmH": (round(chk["second"], 1)
                          if chk["second"] is not None else None),
            "doubt": chk["doubt"]}


def _synoptic_html(markdown: str) -> str:
    """
    Minimal markdown -> HTML for the synoptic block on the web page.

    Escapes first, then re-applies only the inline emphasis the synoptic text
    actually uses, so nothing from the data can inject markup.
    """
    out = _html.escape(markdown)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    paragraphs = [p.strip() for p in out.split("\n\n") if p.strip()]
    rendered = []
    for para in paragraphs:
        para = para.replace("\n", " ")
        if para.startswith("&gt;"):
            body = para[4:].strip()
            rendered.append(f'<div class="quote">{body}</div>')
        else:
            rendered.append(f"<p style='margin:0 0 10px'>{para}</p>")
    return "".join(rendered)


def gradient_payload(day: date, forecasts: dict) -> tuple[list[dict], str]:
    """Same gradient data as the markdown table, shaped for the web page."""
    rows: list[dict] = []
    ghat_total = lee_total = None

    for key in GRADIENT_KEYS:
        pf, site = forecasts.get(key), C.SITES_BY_KEY.get(key)
        if pf is None or site is None:
            continue
        idx = window_indices(pf.times, day, 0, 24)
        if not idx:
            continue
        totals = [sum(ms.at("precipitation", i) or 0.0 for i in idx)
                  for ms in pf.models.values()]
        ms = pf.models.get(PRIMARY_MODEL) or next(iter(pf.models.values()))
        lp = lift_profile(ms, idx)
        terrain, _ = orographic_reading(lp.orographic_850, site.zone)

        median_total = sorted(totals)[len(totals) // 2]
        if site.zone == "ghat":
            ghat_total = max(ghat_total or 0.0, median_total)
        elif site.zone == "leeward":
            lee_total = median_total

        rows.append({
            "name": site.name, "zone": site.zone,
            "lo": round(min(totals), 1), "hi": round(max(totals), 1),
            "wind": f"{compass(lp.wind_850_dir)} {lp.wind_850_speed or 0:.1f} m/s",
            "terrain": terrain, "home": key == C.HOME.key,
        })

    verdict = ""
    if ghat_total is not None and lee_total is not None:
        ratio = ghat_total / lee_total if lee_total > 0.5 else float("inf")
        if ratio >= 3:
            verdict = (f"Rain shadow intact — the Ghat crest is running about "
                       f"{ratio:.0f}x the leeward total. Classic westerly regime.")
        elif ratio >= 1.5:
            verdict = (f"Rain shadow weakening — ghat-to-lee ratio about "
                       f"{ratio:.1f}x. Some spillover east of the crest.")
        else:
            verdict = ("Rain shadow overwhelmed — ghat and leeward totals are "
                       "comparable. The signature of broad ascent and deep "
                       "moisture from an inland system, not a coastal "
                       "orographic event.")
    return rows, verdict


def outlook_payload(pf, ens, today: date, n_days: int = 5) -> list[dict]:
    out: list[dict] = []
    for offset in range(1, n_days + 1):
        d = today + timedelta(days=offset)
        dd = diagnose_day(pf, d, ens=ens, primary_model=PRIMARY_MODEL)
        if dd is None:
            continue
        if dd.ensemble and dd.ensemble.p_measurable is not None:
            chance = f"{dd.ensemble.p_measurable:.0%}"
        else:
            chance = f"{dd.rain.agree_on_occurrence}/{dd.rain.n_models}"
        out.append({
            "day": d.strftime("%a %d %b"), "short": d.strftime("%a"),
            "regime": dd.regime.title(),
            "lo": round(dd.rain.lo, 1), "hi": round(dd.rain.hi, 1),
            "chance": chance,
        })
    return out


def terrain_gradient_section(day: date, forecasts: dict) -> str:
    """
    Guide s15 Step 5: apply terrain. A broad westerly rain signal typically
    under-does windward Ghat enhancement and over-does uniform rain east of the
    crest. Showing the gradient makes the terrain correction visible instead of
    implicit.
    """
    rows = ["| Site | Zone | 24 h rain (range) | 850 hPa wind | Terrain effect |",
            "|---|---|---|---|---|"]
    ghat_total = lee_total = None

    for key in GRADIENT_KEYS:
        pf = forecasts.get(key)
        site = C.SITES_BY_KEY.get(key)
        if pf is None or site is None:
            continue
        idx = window_indices(pf.times, day, 0, 24)
        if not idx:
            continue
        totals = [
            sum(ms.at("precipitation", i) or 0.0 for i in idx)
            for ms in pf.models.values()
        ]
        ms = pf.models.get(PRIMARY_MODEL) or next(iter(pf.models.values()))
        lp = lift_profile(ms, idx)
        value, _note = orographic_reading(lp.orographic_850, site.zone)

        median_total = sorted(totals)[len(totals) // 2]
        if site.zone == "ghat":
            ghat_total = max(ghat_total or 0.0, median_total)
        elif site.zone == "leeward":
            lee_total = median_total

        marker = " **(home)**" if key == C.HOME.key else ""
        rows.append(
            f"| {site.name}{marker} | {site.zone} | "
            f"{min(totals):.0f}–{max(totals):.0f} mm | "
            f"{compass(lp.wind_850_dir)} {lp.wind_850_speed or 0:.1f} m/s | "
            f"{value} |"
        )

    out = "\n".join(rows) + "\n\n"
    out += (
        "> The terrain-effect column is signed relative to **which side of the "
        "crest each site sits on**, which is the whole of Handbook Ch.14. The "
        "same westerly is *upslope* at Matheran and *descending* at Pune — a "
        "raw positive number would invert the rain-shadow logic, so the label "
        "says which is happening.\n\n"
    )

    if ghat_total is not None and lee_total is not None:
        ratio = ghat_total / lee_total if lee_total > 0.5 else float("inf")
        if ratio >= 3:
            verdict = (
                f"**Rain shadow intact.** Ghat crest is running about "
                f"{ratio:.0f}× the leeward total. This is the classic westerly "
                "regime of Handbook Ch.14 — moisture is being wrung out on the "
                "windward slope and Pune stays comparatively dry."
            )
        elif ratio >= 1.5:
            verdict = (
                f"**Rain shadow weakening.** Ghat-to-lee ratio is about "
                f"{ratio:.1f}×. Some spillover east of the crest — moisture is "
                "deep enough to survive the crossing (Guide s11.2)."
            )
        else:
            verdict = (
                "**Rain shadow overwhelmed.** Ghat and leeward totals are "
                "comparable. Guide Case Study E: this is the signature of "
                "broad ascent and deep moisture from an inland system rather "
                "than a coastal orographic event — expect widespread, "
                "longer-lasting rain across the whole region including Pune."
            )
        out += f"> {verdict}\n\n"

    out += (
        "> Guide s11: Kalyan sits in the Thane–Kalyan–Karjat transition belt "
        "and can pick up coastal bands *plus* terrain enhancement, so it "
        "commonly runs between the Santacruz and Matheran figures rather than "
        "tracking either.\n"
    )
    return out


def outlook_section(pf, ens, today: date, n_days: int = 4) -> str:
    """Short forward look so the daily alert is not blind past midnight."""
    rows = ["| Day | Regime | Rain (range) | Rain chance |", "|---|---|---|---|"]
    for offset in range(1, n_days + 1):
        d = today + timedelta(days=offset)
        dd = diagnose_day(pf, d, ens=ens, primary_model=PRIMARY_MODEL)
        if dd is None:
            continue
        if dd.ensemble and dd.ensemble.p_measurable is not None:
            chance = f"{dd.ensemble.p_measurable:.0%}"
        else:
            chance = f"{dd.rain.agree_on_occurrence}/{dd.rain.n_models} models"
        rows.append(
            f"| {d:%a %d %b} | {dd.regime.title()} | "
            f"{dd.rain.lo:.0f}–{dd.rain.hi:.0f} mm | {chance} |"
        )
    out = "\n".join(rows) + "\n\n"
    out += ("> Guide s18: at 3–5 days give the trend and risk window only — "
            "avoid exact hourly or suburb-level claims at this range.\n")
    return out


def run(target_day: date | None = None, *, quiet: bool = False,
        no_notify: bool = False) -> tuple[str, str]:
    issued = datetime.now()
    today = target_day or issued.date()
    season = season_for(today)

    if not quiet:
        print(f"Kalyan West daily bulletin for {today:%Y-%m-%d}")
        print("  fetching multi-model point data...")

    pf = fetch_point(C.HOME, days=7)
    ens = fetch_ensemble(C.HOME, days=7)

    if not quiet:
        print("  fetching terrain-gradient sites...")
    gradient_sites = [C.SITES_BY_KEY[k] for k in GRADIENT_KEYS
                      if k in C.SITES_BY_KEY]
    forecasts = fetch_sites(gradient_sites, days=3)
    forecasts[C.HOME.key] = pf

    if not quiet:
        print("  fetching synoptic pressure field...")
    trough_t, offshore_t, inland_t = synoptic.fetch_synoptic(days=7)
    sp = synoptic.build(trough_t, offshore_t, inland_t, today, season)

    # Where the monsoon actually is, which the calendar does not know. This
    # needs the last ten days, and `past_days` on the main fetch would shift
    # every hourly index downstream, so it takes its own one-model request.
    if not quiet:
        print("  diagnosing the monsoon's state (onset / break / withdrawal)...")
    mstate = None
    try:
        hist = fetch_point(C.HOME, days=1,
                           past_days=withdrawal.LOOKBACK_DAYS,
                           models=[m for m in C.MODELS
                                   if m.key == PRIMARY_MODEL] or None)
        mstate = withdrawal.diagnose(
            hist, today=today, primary=PRIMARY_MODEL,
            trough_lat=getattr(sp.trough, "axis_lat", None))
    except Exception as exc:                       # noqa: BLE001
        # A failed diagnosis must not cost the bulletin. Falling back to the
        # calendar is what the agent did for its whole life until now.
        if not quiet:
            print(f"  ! monsoon-state diagnosis unavailable ({exc})")
    if mstate is not None and mstate.effective_season != season:
        if not quiet:
            print(f"  → season by diagnosis: {mstate.effective_season} "
                  f"(calendar said {season})")
        season = mstate.effective_season
        # Installed globally for this run so the regime classifier, the
        # forecast line and the page labels agree with the monsoon-status
        # card instead of each asking the calendar again.
        set_season_override(season)
        sp = synoptic.build(trough_t, offshore_t, inland_t, today, season)

    if not quiet:
        print("  tracking low pressure systems...")
    sys_pic = systems.analyse(days=7, today=today, quiet=quiet)

    if not quiet:
        print("  sampling upstream drivers (Somali jet, dry-air intrusion)...")
    up = upstream.fetch(days=7, quiet=quiet)

    if not quiet:
        print("  checking which belts are wet...")
    belt_status = beltmod.fetch(now=issued, quiet=quiet)

    if not quiet:
        print("  scoring the last fortnight against what happened...")
    track = recentmod.assess(C.HOME, quiet=quiet)

    dd = diagnose_day(pf, today, ens=ens, primary_model=PRIMARY_MODEL,
                      now=issued)
    if dd is None:
        raise SystemExit(f"no forecast data available for {today}")

    conf = assess_confidence(dd)
    windows = daypart_breakdown(pf, today, PRIMARY_MODEL)
    links = diagnostic_links(C.HOME.lat, C.HOME.lon, season=season)

    # ---- 7-day sequence, thermal outlook, shift alerts -------------------
    week_days = [today + timedelta(days=i) for i in range(7)]
    week_diag = [d for d in
                 (diagnose_day(pf, wd, ens=ens, primary_model=PRIMARY_MODEL,
                               now=issued) for wd in week_days)
                 if d is not None]

    if not quiet:
        print("  building heat/cold outlook...")
    thermal_out = thermal.analyse(C.HOME, pf, week_days,
                                  primary_model=PRIMARY_MODEL, quiet=quiet)

    # The coldest places on the MMR list. Its own batched request for the
    # same 19 sites the weekly run fetches, so both pages give the same
    # answer - the gradient fetch above covers nine sites for three days and
    # would rank a different list. Skipped, never fatal, if it fails.
    coldest = None
    try:
        from .weekly import COLD_SHOW_C, WEEKLY_KEYS
        cold_fc = fetch_sites([C.SITES_BY_KEY[k] for k in WEEKLY_KEYS
                               if k in C.SITES_BY_KEY], days=8)
        c = thermal.coldest_places(cold_fc, week_days, C.SITES_BY_KEY,
                                   primary=PRIMARY_MODEL, now=issued)
        if c["top"] and c["top"][0]["tmin"] <= COLD_SHOW_C:
            coldest = c
    except Exception as exc:                        # noqa: BLE001
        if not quiet:
            print(f"  ! coldest-places ranking unavailable ({exc})")

    # Morning visibility. Costs no fetch: the ingredients ride along on the
    # point data already in hand.
    fog_mornings = fog.outlook(pf, week_days)
    wind_days = wind.outlook(pf, week_days, PRIMARY_MODEL)

    # Air quality. A separate request to Open-Meteo's air-quality endpoint -
    # same provider, no new dependency - and the one new data source in the
    # winter rework. aqi.py says at length what the model cannot see.
    if not quiet:
        print("  reading air quality (CAMS, on CPCB's national scale)...")
    aq_hourly = aqi.fetch(days=len(week_days) + 1)
    aqi_days = aqi.outlook(week_days, hourly=aq_hourly) if aq_hourly else []
    if not quiet and fog_mornings:
        print(f"  morning visibility: {len(fog_mornings)} morning(s) flagged")

    alerts = plain.detect_shifts(week_diag, thermal_outlook=thermal_out,
                                 systems_picture=sys_pic,
                                 fog_mornings=fog_mornings,
                                 wind_days=wind_days,
                                 aqi_days=aqi_days)

    plain_days = []
    for wd in week_diag:
        wconf = assess_confidence(wd)
        wwin = daypart_breakdown(pf, wd.day, PRIMARY_MODEL)
        plain_days.append(plain.describe_day(wd, wconf, wwin,
                                             site_name=C.HOME.name))

    short = nowcast.short_range(pf, primary_model=PRIMARY_MODEL, now=issued)

    if not quiet:
        print("  scanning upstream for approaching rain...")
    scan = nowcast.scan(C.HOME, now=issued, quiet=quiet)

    if not quiet:
        print("  sampling what fell over the last IMD day...")
    obs = observed.fetch_observed(now=issued, quiet=quiet)

    # Where the monsoon is leads the synoptic section: it is the frame every
    # other feature in it gets read inside. The markdown carries the criteria
    # table; the page gets the same facts as a structured card, because
    # _synoptic_html would render a pipe table as literal pipes.
    body = report.render_daily(
        dd, conf, C.HOME, pf, windows, links,
        withdrawal.render(mstate)
        + systems.render_basins(
            systems.basin_outlook(sys_pic),
            cyclone_window=bool(sys_pic and sys_pic.cyclone_window))
        + aqi.render(aqi_days)
        + (thermal.render_coldest(coldest) if coldest else "")
        + wind.render(wind_days)
        + fog.render(fog_mornings) + synoptic.render(sp, sys_pic),
        PRIMARY_MODEL, issued,
    )

    # Fetched here rather than beside its section below, because the top line
    # of the page needs it: the radar is the only thing on this page that
    # knows whether it is raining on someone RIGHT NOW.
    # Both Mumbai radars: the C-band at Veravali leads, Colaba's S-band is the
    # second opinion and the fallback - see radar.fetch_best.
    if not quiet:
        print("  reading the IMD radars (C-band Veravali, S-band Colaba)...")
    scan_img, radar_other = radarmod.fetch_best(
        quiet=quiet, marks=[(C.HOME.lat, C.HOME.lon, "Kalyan West")])
    home_belt = next((b for b in beltmod.BELTS if b.key == "thane_kalyan"), None)
    radar_now = radarmod.now_clause(scan_img, home_belt, beltmod.BELTS,
                                    other=radar_other)

    # ---- nowcast line first: the one line worth reading on a phone ------
    home_area = plain.summarise_areas(
        forecasts, [today], [C.AREAS_BY_KEY[C.HOME_AREA]])
    alert_block = report.h(2, "Right now")
    now_line = plain.nowcast_line(short, home_area, issued,
                                  home_area=C.HOME_AREA, observed=radar_now)
    alert_block += now_line + "\n\n"
    vline = plain.verification_line()
    if vline:
        alert_block += vline + "\n\n"

    alert_block += report.h(2, "⚡ Major weather shifts — next 7 days")
    alert_block += plain.render_alerts(alerts) + "\n"

    weekend = plain.summarise_weekend(plain_days, week_diag)
    plain_block = ""
    if weekend is not None:
        plain_block += report.h(2, "This weekend")
        plain_block += plain.render_weekend(weekend)

    plain_block += report.h(2, "In plain English — day by day")
    plain_block += plain.render_plain_week(plain_days)
    plain_block += ("> Everything below this line is the technical working "
                    "behind these seven lines. The plain version is the "
                    "forecast; the rest is why.\n\n---\n\n")

    body = body.replace("---\n\n## Forecast",
                        "---\n\n" + alert_block + plain_block + "## Forecast", 1)

    # WHAT KIND of rain, before how much. Placed ahead of the observation and
    # nowcast sections because it frames how every number below should be
    # read: the same millimetres mean different weather from different drivers.
    lead_event = None
    if sys_pic and sys_pic.events:
        lead_event = min(sys_pic.events, key=lambda e: e.closest.distance_km)
    today_idx = window_indices(pf.times, today, 0, 24)
    primary_ms = pf.models.get(PRIMARY_MODEL) or next(iter(pf.models.values()))
    rsrc = rsmod.classify(primary_ms, today_idx, season=season,
                          zone=C.HOME.zone, nearest_system=lead_event,
                          day=today, median_mm=dd.rain.median)
    extra = rsmod.render(rsrc, day_label="today")

    # Extra sections specific to the daily product.
    extra += report.h(2, "What fell — last complete IMD day")
    extra += observed.render(obs) if obs else "_Not available this run._\n"
    extra += "\n" + report.h(2, "Now — next few hours")
    extra += nowcast.render(short)
    extra += nowcast.render_scan(scan)
    if not quiet:
        print("  timing the arrivals from a three-model steering wind...")
    steer = arrmod.steering(C.HOME, now=issued, quiet=quiet)
    arrivals_list = arrmod.arrivals(steer, quiet=quiet)

    # Observation first, model second: the radar goes above the modelled belt
    # table rather than below it.
    if scan_img is not None:
        extra += radarmod.render_now(scan_img, beltmod.BELTS,
                                     other=radar_other) + "\n"

    extra += beltmod.render(belt_status)
    extra += arrmod.render(steer, arrivals_list)

    # The upstream scan and the belt table measure different things and can
    # contradict each other. When they do, say so - see reconcile.py.
    belts_note = reconcile.belts_vs_scan(scan, belt_status)
    if belts_note:
        extra += "\n" + belts_note + "\n\n"

    # Flag the case where the hourly rates on this page will understate what
    # a person outside actually experiences - see diagnostics.burst_risk.
    belt_peak = max((b.peak_mm_h for b in (belt_status or [])), default=None)
    burst_level, burst_note = burst_risk(
        dd.stability, dd.moisture, dd.lift, C.HOME.zone, belt_peak)
    if burst_note:
        extra += "\n" + burst_note + "\n\n"
    extra += "\n" + report.h(2, "Track record — forecast against outcome")
    extra += recentmod.render(track)
    extra += upstream.render(up, zone=C.HOME.zone, day=today)
    extra += report.h(2, "Low pressure systems, troughs and storms")
    extra += systems.render(sys_pic)
    extra += report.h(2, "Heat and cold — next 7 days")
    extra += thermal.render(thermal_out) + "\n"
    extra += report.h(2, "Terrain gradient — coast to crest to rain shadow")
    extra += terrain_gradient_section(today, forecasts)
    extra += "\n" + report.h(2, "Next four days")
    extra += outlook_section(pf, ens, today)
    extra += "\n" + report.h(2, "Model comparison on Windy")
    for lk in model_comparison_links(C.HOME.lat, C.HOME.lon):
        extra += f"- **[{lk.title}]({lk.url})** — {lk.why}\n"
    extra += "\n"

    marker = "## Check it on Windy"
    body = body.replace(marker, extra + marker, 1)

    path = C.FORECAST_DIR / f"{today:%Y-%m-%d}_kalyan_west.md"
    path.write_text(body, encoding="utf-8")

    # ---- web dashboard ---------------------------------------------------
    grad_rows, grad_verdict = gradient_payload(today, forecasts)
    payload = web.build_payload(
        dd, conf, C.HOME, pf, windows, PRIMARY_MODEL, issued,
        gradient=grad_rows,
        outlook=outlook_payload(pf, ens, today),
        synoptic_text=_synoptic_html(synoptic.render(sp, sys_pic)),
    )
    payload["gradientVerdict"] = grad_verdict
    payload["seasonKey"] = season
    # The figures the page's tiles, day strip and chart are drawn from.
    payload["dash"] = dashboard.build_daily(pf, week_days, PRIMARY_MODEL,
                                            aq_hourly)
    payload["aqi"] = [{
        "day": f"{a.day:%a %d %b}", "aqi": a.aqi, "category": a.category,
        "dominant": aqi.NAMES.get(a.dominant, a.dominant),
        "pmIndex": a.pm_index,
        "pmCategory": aqi.category(a.pm_index)[0] if a.pm_index else None,
        "ozoneLed": a.ozone_led,
        "clean": a.cleanest_hour, "dirty": a.dirtiest_hour,
        "sentence": a.sentence,
    } for a in aqi_days]
    payload["aqiCaveat"] = aqi.CAVEAT
    payload["coldest"] = coldest
    # Rain-first in the monsoon, weather-first otherwise - from the DIAGNOSED
    # season, so a late withdrawal keeps the rain page for as long as the
    # monsoon is actually here and an early one hands over as soon as it goes.
    payload["pageMode"] = "rain" if season == "monsoon" else "weather"
    # The Bay of Bengal is the engine behind northeast-monsoon rain, so the
    # daily page carries the basin outlook too now, not just the MMR week.
    _basins = systems.basin_outlook(sys_pic)
    payload["basins"] = [
        {"basin": b.basin, "status": b.status, "headline": b.headline,
         "detail": b.detail, "genesis": b.genesis_day,
         "depth": round(b.peak_depth, 1), "closestKm": b.closest_km,
         "windyPressure": b.windy_pressure, "windyWind": b.windy_wind}
        for b in _basins
    ]
    payload["wind"] = [{
        "day": f"{w.day:%a %d %b}",
        "maxMs": None if w.max_ms is None else round(w.max_ms, 1),
        "gustKmph": None if w.max_gust is None else round(w.max_gust * 3.6),
        "from": compass(w.prevailing),
        "beaufort": w.beaufort,
        "seaBreezeHour": w.sea_breeze_hour,
        "feels": None if w.feels_max is None else round(w.feels_max),
        "temp": None if w.temp_at_feels is None else round(w.temp_at_feels),
        "gap": None if w.feels_gap is None else round(w.feels_gap),
        "band": w.band[0] if w.band else None,
        "bandNote": w.band[1] if w.band else None,
        "sentence": w.sentence,
    } for w in wind_days if w.sentence]
    if fog_mornings:
        payload["fog"] = [{
            "day": f"{f.day:%a %d %b}", "level": f.level,
            "sentence": f.sentence, "agree": f.agree, "total": f.total,
            "models": [{"name": m.model, "level": m.level,
                        "dep": None if m.depression is None
                        else round(m.depression, 1),
                        "wind": None if m.wind is None else round(m.wind, 1),
                        "cool": None if m.cooling is None
                        else round(m.cooling, 1),
                        "vis": m.visibility_m} for m in f.models],
        } for f in fog_mornings]
    if mstate is not None and mstate.state != "outside":
        payload["monsoonState"] = {
            "state": mstate.state, "label": mstate.label,
            "sentence": mstate.sentence,
            "calendar": C.SEASON_LABELS.get(mstate.calendar_season,
                                            mstate.calendar_season),
            "diagnosed": C.SEASON_LABELS.get(mstate.effective_season,
                                             mstate.effective_season),
            "disagrees": mstate.effective_season != mstate.calendar_season,
            "met": mstate.met, "of": len(mstate.criteria),
            # The southwest monsoon's withdrawal tests answered their question
            # in October. Showing them again in December would be a table of
            # settled facts presented as if they were still in play.
            "criteria": ([] if mstate.calendar_season == "winter" else
                         [{"name": n, "ok": ok, "why": w}
                          for n, ok, w in mstate.criteria]),
            "note": mstate.source_note,
        }
    payload["rainSource"] = {
        "key": rsrc.key, "label": rsrc.label,
        "headline": rsrc.headline, "detail": rsrc.detail,
        "terrain": rsrc.terrain_note,
        "thunder": rsrc.thunder_risk,
        "burst": (round(rsrc.burst_share, 3)
                  if rsrc.burst_share is not None else None),
        "windFrom": (round(rsrc.wind_from) if rsrc.wind_from is not None else None),
        "windMs": (round(rsrc.wind_ms, 1) if rsrc.wind_ms is not None else None),
        "systemKm": (round(rsrc.system_km) if rsrc.system_km else None),
        "contributors": rsrc.contributors,
    }
    # Radar: observation, so the card renders above the modelled belts.
    if scan_img is not None:
        # The C-band picture is shown whether or not it is the radar being
        # read - with its own time, so an older frame is labelled as one.
        cband = next((r for r in (scan_img, radar_other)
                      if r is not None and r.short_name == "C-band"), None)
        payload["radarNow"] = {
            "site": scan_img.site,
            "when": radarmod.when_phrase(scan_img),
            "timeExact": scan_img.time_exact,
            "at": (scan_img.scanned_at.strftime("%H:%M")
                   if scan_img.scanned_at else None),
            "ageMin": (round(scan_img.age_minutes)
                       if scan_img.age_minutes is not None else None),
            "note": scan_img.note,
            "peakDbz": scan_img.scene_max_dbz,
            "peakMmH": (round(radarmod.dbz_to_mm_h(scan_img.scene_max_dbz), 1)
                        if scan_img.scene_max_dbz else 0),
            "secondName": (radar_other.short_name
                           if radarmod.fresh(radar_other)
                           and scan_img.check_ok else None),
            "checkNote": scan_img.check_note,
            "belts": [_radar_belt(scan_img, radar_other, b)
                      for b in beltmod.BELTS],
            "image": cband.image if cband else None,
            "imageWhen": radarmod.when_phrase(cband) if cband else None,
            "imageAgeMin": (round(cband.age_minutes)
                            if cband and cband.age_minutes is not None
                            else None),
            "legend": [[v, c] for v, c in cband.legend] if cband else [],
        }
    payload["nowLine"] = now_line
    payload["alerts"] = [
        {"severity": a.severity, "icon": a.icon, "title": a.title,
         "body": a.body, "label": plain.SEVERITY_LABEL.get(a.severity, "")}
        for a in alerts
    ]
    # Each day carries BOTH the finished sentences and the facts they were
    # built from. The facts let `wxagent render` regenerate the wording with no
    # network access at all - without them, every phrasing change waited on a
    # full rebuild and therefore on the API budget.
    day_fact_map = {}
    for wd in week_diag:
        wconf = assess_confidence(wd)
        wwin = daypart_breakdown(pf, wd.day, PRIMARY_MODEL)
        day_fact_map[wd.day] = plain.day_facts(wd, wconf, wwin)

    payload["plainWeek"] = [
        {"day": p.day.strftime("%A %d %B"), "short": p.day.strftime("%a"),
         "iso": p.day.isoformat(),
         "icon": p.icon, "headline": p.headline, "detail": p.detail,
         "advice": p.advice, "confidence": p.confidence,
         "isWeekend": p.day.weekday() in (5, 6),
         "facts": day_fact_map.get(p.day, {})}
        for p in plain_days
    ]
    # Area figures are carried on the daily payload too, so Sam can
    # answer "what about Thane" without the reader switching pages.
    #
    # The daily run only fetches the terrain-gradient sites, so this covers a
    # SUBSET of the nine MMR areas. It is flagged as partial: without that,
    # "wettest place this week" would confidently name a winner from an
    # incomplete field. The full breakdown comes from the weekly run.
    area_rows = plain.summarise_areas(forecasts, week_days, C.MMR_AREAS)
    payload["areas"] = [
        {"key": a.key, "name": a.name, "character": a.character,
         "weekMm": round(a.week_mm, 1), "accumulation": a.accumulation,
         "wettestDay": a.wettest_day.strftime("%a %d") if a.wettest_day else "",
         "plain": a.plain, "rank": a.rank, "home": a.key == C.HOME_AREA}
        for a in area_rows
    ]
    payload["areasPartial"] = len(area_rows) < len(C.MMR_AREAS)
    payload["areasTotal"] = len(C.MMR_AREAS)

    weekend = plain.summarise_weekend(plain_days, week_diag)
    payload["weekend"] = ({
        "verdict": weekend.verdict, "plans": weekend.plans,
        "days": [d.day.strftime("%A %d %B") for d in weekend.days],
    } if weekend else None)
    payload["thermal"] = {
        "headline": thermal_out.headline,
        "caveat": thermal_out.caveat,
        "stationType": thermal_out.station_type,
        # What the "distance from a heatwave" card measures against.
        "limits": {
            "heat": thermal.HEAT_THRESHOLD[thermal_out.station_type],
            "heatDep": thermal.HEAT_DEPARTURE,
            "cold": thermal.COLD_THRESHOLD[thermal_out.station_type],
            "coldDep": thermal.COLD_DEPARTURE,
        },
        "days": [
            {"day": t.day.strftime("%a %d %b"),
             "tmax": t.tmax, "tmin": t.tmin,
             "depMax": t.departure_max, "depMin": t.departure_min,
             "heatIndex": t.heat_index,
             "heatFlag": t.heat_flag, "coldFlag": t.cold_flag,
             "note": t.note}
            for t in thermal_out.days
        ],
    }
    payload["track"] = {
        "available": bool(track and track.verified),
        "summary": track.summary if track else "",
        "verified": len(track.verified) if track else 0,
        "correct": track.n_correct if track else 0,
        "bandPct": (round(track.band_accuracy * 100)
                    if track and track.band_accuracy is not None else None),
        "maeWet": (round(track.mae_wet, 1)
                   if track and track.mae_wet is not None else None),
        "baseRate": (round(track.base_rate * 100)
                     if track and track.base_rate is not None else None),
        "days": [
            {"day": d.day.isoformat(), "label": d.day.strftime("%a %d"),
             "fc": d.forecast_mm, "obs": d.observed_mm,
             "verdict": d.verdict or "", "band": d.band_match}
            for d in (track.days if track else [])
            if d.forecast_mm is not None or d.observed_mm is not None
        ],
    }
    payload["arrivals"] = {
        "available": bool(steer and arrivals_list),
        "fromDeg": round(steer.from_deg) if steer else None,
        "speedKmh": round(steer.speed_kmh) if steer else None,
        "agreement": steer.agreement if steer else "",
        "perModel": ({k: [round(v[0]), round(v[1])]
                      for k, v in steer.per_model.items()} if steer else {}),
        "list": [
            {"key": a.belt_key, "name": a.belt_name,
             "km": a.distance_km, "mmH": round(a.mm_h, 1),
             "eta": a.eta_min, "etaLo": a.eta_lo_min, "etaHi": a.eta_hi_min,
             "now": a.raining_now, "sentence": a.sentence}
            for a in arrivals_list
        ],
    }
    payload["beltsNote"] = belts_note
    payload["burst"] = {"level": burst_level, "note": burst_note}
    payload["belts"] = {
        "available": bool(belt_status),
        "headline": beltmod.headline(belt_status) if belt_status else "",
        "list": [
            {"name": b.belt.name, "zone": b.belt.zone, "key": b.belt.key,
             "state": b.state, "sentence": b.sentence,
             "nowMmH": round(b.now_mm_h, 1), "peakMmH": round(b.peak_mm_h, 1),
             "place": b.wettest_place, "eta": b.eta_hours,
             "hours": [round(v, 1) for v in b.hours],
             "hourLabels": b.hour_labels}
            for b in (belt_status or [])
        ],
    }
    up_today = up.for_day(today) if up else None
    payload["upstream"] = {
        "available": bool(up_today),
        "jet": up_today.jet_label if up_today else "",
        "jetNote": up_today.jet_note if up_today else "",
        "jetSpeed": (round(up_today.corridor_speed)
                     if up_today and up_today.corridor_speed is not None else None),
        "jetDir": (upstream.compass(up_today.corridor_dir)
                   if up_today else ""),
        "coreSpeed": (round(up_today.core_speed)
                      if up_today and up_today.core_speed is not None else None),
        "sourceSupports": (up_today.source_supports if up_today else None),
        "dry": up_today.dry_label if up_today else "",
        "dryNote": up_today.dry_note if up_today else "",
        "midRh": (round(up_today.mid_rh)
                  if up_today and up_today.mid_rh is not None else None),
        "rh700": (round(up_today.rh700)
                  if up_today and up_today.rh700 is not None else None),
        "advection": up_today.advection_state if up_today else "",
        "reading": upstream.zone_reading(up_today, C.HOME.zone) if up_today else "",
        "week": [
            {"day": d.day.isoformat(),
             "jet": d.jet_label,
             "jetSpeed": round(d.corridor_speed) if d.corridor_speed is not None else None,
             "dry": d.dry_label,
             "midRh": round(d.mid_rh) if d.mid_rh is not None else None,
             "advection": d.advection_state}
            for d in (up.days if up else [])
        ],
    }
    payload["systems"] = {
        "trough": sys_pic.trough.note if sys_pic else "",
        "troughPresent": bool(sys_pic and sys_pic.trough.present),
        "cycloneWindow": bool(sys_pic and sys_pic.cyclone_window),
        "list": [
            {"relevance": e.relevance, "headline": e.headline,
             "reasoning": e.reasoning,
             "distanceKm": round(e.closest.distance_km),
             "pressure": round(e.min_pressure, 1),
             "closestDay": e.closest_day(),
             "centres": len(e.members),
             "movedKm": round(e.lead.track.moved_km),
             "motion": e.lead.track.motion,
             "durationH": round(e.lead.track.duration_hours),
             "points": e.possibilities()}
            for e in (sys_pic.events if sys_pic else [])
        ],
    }
    # Rain split by time of day, for today (donut) and across the week
    # (heatmap). Both answer "when in the day", which the daily total hides.
    payload["dayparts"] = [
        {"label": w.label, "mm": round(w.total_mm, 1)} for w in windows
    ]
    heat_days, heat_cells = [], []
    part_labels = [lbl for lbl, _lo, _hi in plain.DAYPART_ORDER]
    for wd in week_diag:
        heat_days.append(wd.day.strftime("%a %d"))
    for lbl, lo, hi in plain.DAYPART_ORDER:
        row = []
        for wd in week_diag:
            idx = window_indices(pf.times, wd.day, lo, hi)
            ms = pf.models.get(PRIMARY_MODEL) or next(iter(pf.models.values()))
            row.append(round(sum(ms.at("precipitation", i) or 0.0
                                 for i in idx), 1))
        heat_cells.append(row)
    payload["heatmap"] = {"days": heat_days, "parts": part_labels,
                          "cells": heat_cells}

    payload["nowcast"] = {
        "verdict": short.verdict if short else "",
        "trend": short.trend if short else "",
        "hours": [{"t": dt.strftime("%H:%M"), "mm": round(v, 1)}
                  for dt, v in (short.hours if short else [])],
        "radar": [{"url": nowcast.radar_url(p), "name": n, "why": w}
                  for p, n, w in nowcast.IMD_RADAR_PRODUCTS],
        "radarPage": nowcast.IMD_RADAR_PAGE,
        "rainviewer": nowcast.RAINVIEWER_MAP,
        "questions": list(nowcast.RADAR_SCAN_QUESTIONS),
        "scan": ([{"q": q, "a": a} for q, a in scan.answers] if scan else []),
        "scanAt": (scan.generated.strftime("%H:%M") if scan else ""),
        "scanEta": (round(scan.eta_hours, 1)
                    if scan and scan.eta_hours else None),
        # Drives the cross-section animation: the steering speed sets how fast
        # the cells cross it, so a racing band and a crawling one look
        # different on the page rather than both drifting at some default.
        "scanSteerKmh": (round(scan.steer_speed_kmh) if scan else None),
        "scanFrom": (nowcast.compass_from(scan.upstream_bearing)
                     if scan else ""),
        "limits": list(nowcast.RADAR_LIMITS),
    }
    html = web.render(payload, links,
                      model_comparison_links(C.HOME.lat, C.HOME.lon))
    page = C.FORECAST_DIR / "index.html"
    page.write_text(html, encoding="utf-8")

    # Cached so `python -m wxagent publish` can combine the latest daily and
    # weekly views into one page without re-fetching either.
    web.cache_payload(payload, web.DAILY_CACHE)

    # Keep artifact.html in step with every scheduled run. Without this it was
    # only rebuilt when `render`/`publish` was invoked by hand, so the shared
    # link silently drifted days behind the local pages.
    weekly_cached = web.load_payload(web.WEEKLY_CACHE)
    if weekly_cached is not None:
        try:
            (C.FORECAST_DIR / "artifact.html").write_text(
                web.render_artifact(
                    payload, weekly_cached, links,
                    model_comparison_links(C.HOME.lat, C.HOME.lon)),
                encoding="utf-8")
        except Exception as exc:                  # noqa: BLE001
            print(f"  ! could not refresh artifact.html: {exc}")
    web.cache_payload(
        {"windy": [{"title": l.title, "url": l.url, "why": l.why} for l in links],
         "models": [{"title": l.title, "url": l.url, "why": l.why}
                    for l in model_comparison_links(C.HOME.lat, C.HOME.lon)]},
        C.CACHE_DIR / "links.json")

    # The notification leads with the most severe shift alert when there is
    # one - a "sharp jump in rain on Friday" is worth interrupting someone for
    # in a way that today's millimetre range is not.
    head = headline(dd, conf, C.HOME.name)
    if alerts and alerts[0].severity in ("critical", "warning"):
        head = f"{alerts[0].icon} {alerts[0].title}. {head}"

    log_forecast(dd, conf, C.HOME.key, issued)

    # Close the loop automatically. Guide s26 makes the log the thing that
    # turns practice into skill, but a log that needs a manual entry per day
    # simply stays empty - so past forecasts are scored against the ERA5
    # archive as soon as the day is old enough, without being asked.
    try:
        filled, pending = auto_fill(today=today, quiet=quiet)
        if filled and not quiet:
            print(f"  verified {filled} past forecast(s) against observations"
                  + (f"; {pending} still awaiting data" if pending else ""))
    except Exception as exc:                      # noqa: BLE001
        if not quiet:
            print(f"  ! auto-verification skipped: {exc}")

    if not quiet:
        print(f"\n{head}\n")
        print(f"  written: {path}")
        print(f"  webpage: {page}")

    # Clicking the toast opens the dashboard, not the raw markdown.
    if not no_notify:
        notify(f"Rain outlook — {C.HOME.name}", head,
               launch=page.resolve().as_uri())

    return head, str(path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Daily rain bulletin for Kalyan West.")
    ap.add_argument("--date", help="YYYY-MM-DD (default: today)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--no-notify", action="store_true")
    args = ap.parse_args(argv)

    day = date.fromisoformat(args.date) if args.date else None
    # QuotaExhausted is handled centrally in __main__.main() so every command
    # degrades identically; nothing to catch here.
    run(day, quiet=args.quiet, no_notify=args.no_notify)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
