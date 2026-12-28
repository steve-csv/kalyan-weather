"""
Self-contained HTML dashboard.

Writes forecasts/index.html - a single file, no server, no external requests.
Open it in a browser or bookmark it; each scheduled run rewrites it in place.

Chart design follows the data-viz method: form chosen by the data's job, color
assigned last. Rainfall is *magnitude*, so it takes the single sequential blue
rather than categorical hues; IMD severity is *status*, so it takes the reserved
status palette and always ships with an icon and a text label, never color
alone. Palette values are the validated reference instance.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any, Sequence

from . import config as C
from . import samkb
from .diagnostics import (
    DayDiagnosis, compass, imd_category, orographic_reading, season_for,
    window_indices,
)
from .doctrine import Confidence, TimingWindow


# --------------------------------------------------------------------------
# IMD band -> status role (icon + label always accompany the color)
# --------------------------------------------------------------------------

def imd_status(mm: float | None) -> tuple[str, str]:
    """Return (status_role, icon). Status colors are reserved, never series."""
    if mm is None:
        return ("none", "·")
    if mm < C.MEASURABLE_RAIN_MM:
        return ("none", "○")
    if mm < 15.6:
        return ("good", "◔")
    if mm < 64.5:
        return ("warning", "◑")
    if mm < 124.5:
        return ("serious", "◕")
    return ("critical", "●")


def confidence_rank(level: str) -> int:
    order = ("very low", "low", "moderate", "moderate-high", "high")
    return order.index(level) + 1 if level in order else 0


# --------------------------------------------------------------------------
# Payload assembly
# --------------------------------------------------------------------------

def build_payload(dd: DayDiagnosis, conf: Confidence, site, pf,
                  windows: Sequence[TimingWindow], primary_model: str,
                  issued: datetime, *,
                  gradient: list[dict[str, Any]] | None = None,
                  outlook: list[dict[str, Any]] | None = None,
                  synoptic_text: str = "",
                  week_regime: tuple[str, str] | None = None) -> dict:
    ms = pf.models.get(primary_model) or next(iter(pf.models.values()))
    idx = window_indices(pf.times, dd.day, 0, 24)
    hourly = [
        {"h": int(pf.times[i][11:13]), "mm": round(ms.at("precipitation", i) or 0.0, 2)}
        for i in idx
    ]

    ep = dd.ensemble
    status, icon = imd_status(dd.rain.hi)

    return {
        "site": site.name,
        "issued": issued.strftime("%d %b %Y, %H:%M IST"),
        "validDate": dd.day.strftime("%A %d %B %Y"),
        "leadHours": dd.lead_hours,
        "season": C.SEASON_LABELS[season_for(dd.day)],
        "regime": dd.regime,
        "regimeNote": dd.regime_note,
        "mechanism": dd.mechanism,
        "synoptic": synoptic_text,
        "weekRegime": ({"label": week_regime[0], "note": week_regime[1]}
                       if week_regime else None),

        "probability": (round(ep.p_measurable * 100) if ep and
                        ep.p_measurable is not None else None),
        "probHeavy": (round(ep.p_heavy * 100) if ep and
                      ep.p_heavy is not None else None),
        "members": ep.n_members if ep else None,
        "modelAgreement": f"{dd.rain.agree_on_occurrence}/{dd.rain.n_models}",

        "rainLo": round(dd.rain.lo, 1),
        "rainHi": round(dd.rain.hi, 1),
        "rainMedian": round(dd.rain.median, 1),
        "categoryLo": dd.rain.category_lo,
        "categoryHi": dd.rain.category_hi,
        "status": status,
        "statusIcon": icon,
        "spreadWarning": dd.rain.scenario_note,
        "models": [{"name": k, "mm": round(v, 1),
                    "band": imd_category(v)[0],
                    "status": imd_status(v)[0]}
                   for k, v in dd.rain.per_model.items()],

        "character": dd.organisation.character,
        "characterNote": dd.organisation.note,
        "wetHours": dd.organisation.wet_hours,
        "longestRun": dd.organisation.longest_run_h,
        "peakRate": round(dd.organisation.max_hourly or 0.0, 1),

        "hourly": hourly,
        "windows": [{"label": w.label, "start": w.start_hour, "end": w.end_hour,
                     "mm": round(w.total_mm, 1), "peak": round(w.peak_mm_h, 1),
                     "risk": w.risk} for w in windows],

        "confidence": {
            "occurrence": conf.occurrence, "amount": conf.amount,
            "timing": conf.timing, "rationale": conf.rationale,
            "occurrenceRank": confidence_rank(conf.occurrence),
            "amountRank": confidence_rank(conf.amount),
            "timingRank": confidence_rank(conf.timing),
        },

        "ingredients": {
            "dewPoint": _r(dd.moisture.dew_point, 1),
            "spread": _r(dd.moisture.spread, 1),
            "rh925": _r(dd.moisture.rh_925, 0),
            "rh850": _r(dd.moisture.rh_850, 0),
            "rh700": _r(dd.moisture.rh_700, 0),
            "pwat": _r(dd.moisture.pwat, 0),
            "depthClass": dd.moisture.depth_class,
            "moistureNote": dd.moisture.interpretation,
            "wind850Dir": compass(dd.lift.wind_850_dir),
            "wind850Speed": _r(dd.lift.wind_850_speed, 1),
            "wind925Dir": compass(dd.lift.wind_925_dir),
            "wind925Speed": _r(dd.lift.wind_925_speed, 1),
            "orographic": _r(dd.lift.orographic_850, 1),
            "forcingClass": dd.lift.forcing_class,
            "liftNote": dd.lift.interpretation,
            "capePeak": _r(dd.stability.cape_peak, 0),
            "capeClass": dd.stability.cape_class,
            "shear": _r(dd.stability.shear_925_500, 1),
            "shearClass": dd.stability.shear_class,
            "stormMode": dd.stability.storm_mode,
        },

        "gradient": gradient or [],
        "outlook": outlook or [],
        "thresholds": {
            "orogModerate": C.OROG_MODERATE,
            "orogStrong": C.OROG_STRONG,
            "orogVeryStrong": C.OROG_VERY_STRONG,
        },
        "tideUrl": C.TIDE_TABLE_URL,
        "imdUrls": C.IMD_URLS,
        "heavyThreshold": C.HEAVY_DAY_MM,
        # Browser-side map embed. Necessarily visible in the page source -
        # that is inherent to a client-side map key, which is why it wants a
        # domain restriction rather than secrecy.
        "windyMapKey": C.WINDY_MAP_KEY,
        "lat": site.lat, "lon": site.lon,
    }


def _r(value: float | None, places: int) -> float | None:
    return None if value is None else round(value, places)


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------

def build_weekly_payload(days: list, wind_rows: list[dict],
                         site_rows: list[dict], trough_rows: list[dict],
                         narratives: list[dict], regime: tuple[str, str],
                         issued: datetime, synoptic_text: str) -> dict:
    """Payload for the weekly MMR page. Same shell, different layout."""
    return {
        "page": "weekly",
        "site": "Mumbai MMR",
        "issued": issued.strftime("%d %b %Y, %H:%M IST"),
        "validDate": f"{days[0]:%a %d %b} – {days[-1]:%a %d %b %Y}",
        "season": C.SEASON_LABELS[season_for(days[0])],
        "weekRegime": {"label": regime[0], "note": regime[1]},
        "synoptic": synoptic_text,
        "windRows": wind_rows,
        "siteRows": site_rows,
        "troughRows": trough_rows,
        "narratives": narratives,
        "thresholds": {
            "orogWeak": C.OROG_WEAK,
            "orogModerate": C.OROG_MODERATE,
            "orogStrong": C.OROG_STRONG,
            "orogVeryStrong": C.OROG_VERY_STRONG,
        },
        "tideUrl": C.TIDE_TABLE_URL,
        "imdUrls": C.IMD_URLS,
        "windyMapKey": C.WINDY_MAP_KEY,
        "lat": C.HOME.lat, "lon": C.HOME.lon,
    }


def render(payload: dict, windy_links: list, model_links: list, *,
           weekly: dict | None = None, public: bool = False,
           carry_key: bool = True) -> str:
    """Render a standalone page. Pass `weekly` to add the tabbed week view."""
    # Config-derived values are injected at RENDER time, not read from the
    # cached payload. A cache written before a setting existed would otherwise
    # keep suppressing it until the next full forecast run - which is exactly
    # how the Windy map key silently failed to appear.
    # A PUBLIC build carries no credentials. The Windy map key would otherwise
    # be embedded in plain sight in a world-readable page - and a repository
    # scanner will flag it even though this particular key is inert. The map
    # simply does not appear on the public build.
    map_key = "" if (public or not carry_key) else C.WINDY_MAP_KEY

    payload = dict(payload)
    payload.setdefault("lat", C.HOME.lat)
    payload.setdefault("lon", C.HOME.lon)
    payload["windyMapKey"] = map_key
    payload["public"] = public
    if weekly is not None:
        weekly = dict(weekly)
        weekly["windyMapKey"] = map_key
        weekly["public"] = public
        weekly.setdefault("lat", C.HOME.lat)
        weekly.setdefault("lon", C.HOME.lon)

    data = json.dumps(payload, ensure_ascii=False)
    week = json.dumps(weekly, ensure_ascii=False) if weekly else "null"
    links = json.dumps(
        [{"title": lk.title, "url": lk.url, "why": lk.why} for lk in windy_links],
        ensure_ascii=False)
    mlinks = json.dumps(
        [{"title": lk.title, "url": lk.url, "why": lk.why} for lk in model_links],
        ensure_ascii=False)

    site = payload.get('site', 'Kalyan West')
    title = ("Mumbai MMR — week ahead" if payload.get("page") == "weekly"
             else f"Weather — {site}" if payload.get("pageMode") == "weather"
             else f"Rain forecast — {site}")

    return _TEMPLATE.replace("__TITLE__", _escape(title)) \
                    .replace("__DATA__", data) \
                    .replace("__WEEKLY__", week) \
                    .replace("__LINKS__", links) \
                    .replace("__MLINKS__", mlinks) \
                    .replace("__SAMKB__", json.dumps(samkb.KB, ensure_ascii=False))


def render_artifact(payload: dict, weekly: dict, windy_links: list,
                    model_links: list) -> str:
    """
    The variant published as a claude.ai Artifact: one complete document.

    Both views ship in it as tabs, so a single URL carries the whole forecast,
    and the page's own light/dark button is left out because the host has one.
    """
    payload = dict(payload)
    payload["artifact"] = True

    # No map key: the Artifact sandbox only loads scripts from two CDNs, so
    # Windy's map library cannot run there anyway, and the page can be shared
    # further than the owner - the same reason the public build drops it.
    full = render(payload, windy_links, model_links, weekly=weekly,
                  carry_key=False)

    if "<style>" not in full or "<body>" not in full:   # template changed shape
        raise RuntimeError("could not split template for artifact rendering")
    about = ("An interactive weather dashboard for Kalyan West and the Mumbai "
             "Metropolitan Region. Pick a day and a figure to see it hour by "
             "hour from three weather models, or compare 19 places on a map. "
             "Also covers air quality, fog, storms, rain and radar, and its own "
             "track record. Coloured sky blue in winter, dark grey in the "
             "monsoon and yellow in clear summer weather. Unofficial.")
    return full.replace(
        "</title>", f'</title>\n<meta name="claude:search" content="{about}">', 1)


def _escape(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace('"', "&quot;"))


# --------------------------------------------------------------------------
# Payload cache - lets `publish` combine the latest daily and weekly runs
# without re-fetching either.
# --------------------------------------------------------------------------

DAILY_CACHE = C.CACHE_DIR / "daily_payload.json"
WEEKLY_CACHE = C.CACHE_DIR / "weekly_payload.json"


def cache_payload(payload: dict, path) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def load_payload(path) -> dict | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
/* Orbitron stands in for Ethnocentric, a commercial face no CDN this page may
   load from carries; Rajdhani takes the squared feel down into labels. Long
   text stays on the system stack. */
@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@600;700;800&family=Rajdhani:wght@500;600;700&display=swap');

/* ---- the three seasons ---------------------------------------------------
   The page is coloured by the weather it reports: sky blue in winter, dark
   grey in the monsoon, yellow under clear summer skies. season() in the
   script picks one from the DIAGNOSED season, never the calendar.

   Each token is written once as light-dark(light, dark). The monsoon is dark
   grey in both themes - that is what was asked for, and what the sky does -
   so it pins color-scheme to dark and only deepens when the reader's theme is
   dark. Every text token is 4.5:1 or better on its own surface. */
:root{
  color-scheme:light dark;
  --font-display:"Orbitron",ui-sans-serif,system-ui,"Segoe UI",sans-serif;
  --font-ui:"Rajdhani",ui-sans-serif,system-ui,"Segoe UI",sans-serif;
  --font-body:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,
              "Helvetica Neue",Arial,sans-serif;

  /* winter - also the fallback before the script has run */
  --sky:light-dark(#8fd0f7,#175a86);
  --ridge1:light-dark(#69b4e2,#114668); --ridge2:light-dark(#4596cb,#0c344f);
  --sun:light-dark(#fff3c9,#cfe6f5);
  --plane:light-dark(#e9f6fe,#081924); --surface-1:light-dark(#ffffff,#10293b);
  --raise:light-dark(#dceffb,#17384f);
  --text-primary:light-dark(#06243a,#eaf6fe);
  --text-secondary:light-dark(#274759,#b9d1e1);
  --muted:light-dark(#466377,#96b2c5);
  --grid:light-dark(#d2e6f3,#20455c); --axis:light-dark(#8fb5cd,#4a7490);
  --accent:light-dark(#0a5fa0,#7ecbfb); --on-accent:light-dark(#ffffff,#06243a);
  --sea:light-dark(#b9e0f7,#0b2233);

  /* the three models, fixed whatever the season: colour follows the model.
     Checked with the palette validator on every surface above and below. */
  --m1:light-dark(#1668b8,#4a9be8); --m2:light-dark(#c2410c,#e8743b);
  --m3:light-dark(#0f8a5f,#2fae7d);

  /* severity keeps its own hues in every season, and always has a word
     beside it */
  --good:light-dark(#1a7434,#6fd487); --warning:light-dark(#855700,#f0bf4c);
  --serious:light-dark(#ad4308,#ff9f69); --critical:light-dark(#b51d1d,#ff8b83);

  --border:color-mix(in srgb,var(--text-primary) 15%,transparent);
  --series-1:var(--accent);
  --seq-250:color-mix(in oklab,var(--accent) 34%,var(--surface-1));
  --seq-400:color-mix(in oklab,var(--accent) 58%,var(--surface-1));
  --seq-550:color-mix(in oklab,var(--accent) 80%,var(--surface-1));
  --seq-650:var(--accent);
  --radius:14px;
}
:root[data-theme="light"]{color-scheme:light}
:root[data-theme="dark"]{color-scheme:dark}

:root[data-season="summer"]{
  --sky:light-dark(#ffcf33,#755600);
  --ridge1:light-dark(#f3b41c,#573d00); --ridge2:light-dark(#dc930c,#3a2900);
  --sun:light-dark(#ff8f0f,#ffc933);
  --plane:light-dark(#fff5d0,#171102); --surface-1:light-dark(#fffdf2,#2a2108);
  --raise:light-dark(#ffedb0,#3b2f0f);
  --text-primary:light-dark(#2a1e00,#fff4d2);
  --text-secondary:light-dark(#55430e,#dfcf9f);
  --muted:light-dark(#695415,#bfad79);
  --grid:light-dark(#f0e1ac,#463915); --axis:light-dark(#c5ac5f,#85702d);
  --accent:light-dark(#9a3d00,#ffcb3b); --on-accent:light-dark(#ffffff,#2a1e00);
  --sea:light-dark(#f7e2a0,#211903);
}
:root[data-season="monsoon"]{
  color-scheme:dark;
  --sky:#4b5158; --ridge1:#3a3f45; --ridge2:#2a2e33; --sun:#99a2ab;
  --plane:#30343a; --surface-1:#3d4249; --raise:#4a5058;
  --text-primary:#f7f9fb; --text-secondary:#d7dde3; --muted:#bac2ca;
  --grid:#525962; --axis:#828b95; --accent:#93d3ff; --on-accent:#0d2231;
  --sea:#2a2e33;
}
:root[data-season="monsoon"][data-theme="dark"]{
  --sky:#24282c; --ridge1:#1c1f23; --ridge2:#141619; --sun:#6d757d;
  --plane:#121416; --surface-1:#1f2226; --raise:#2a2e33; --grid:#353a40;
  --axis:#626a73; --sea:#16181b;
}
@media (prefers-color-scheme:dark){
  :root[data-season="monsoon"]:not([data-theme="light"]){
    --sky:#24282c; --ridge1:#1c1f23; --ridge2:#141619; --sun:#6d757d;
    --plane:#121416; --surface-1:#1f2226; --raise:#2a2e33; --grid:#353a40;
    --axis:#626a73; --sea:#16181b;
  }
}

*{box-sizing:border-box;min-width:0}
html{scroll-padding-top:12px}
body{margin:0;background:var(--plane);color:var(--text-primary);
  font:16px/1.55 var(--font-body);-webkit-font-smoothing:antialiased;
  overflow-x:clip}
.in{max-width:1180px;margin:0 auto;padding:0 16px}
main.in{padding-bottom:56px}
h1,h2,h3,p{margin:0}
h1{font:800 22px/1.15 var(--font-display);text-wrap:balance}
h2{font:700 17px/1.25 var(--font-display);margin:0 0 12px;text-wrap:balance}
h3{font:700 17px/1.3 var(--font-ui);margin:18px 0 8px}
b{font-weight:650}
a{color:var(--accent);text-underline-offset:3px}
button,input{font:inherit;color:inherit}
button{cursor:pointer}
:where(a,button,summary,input,[tabindex]):focus-visible{
  outline:3px solid var(--accent);outline-offset:2px;border-radius:8px}
svg{display:block}
.sub,.pc{color:var(--muted);font-size:14px}
.muted{color:var(--muted)}
.num{font-variant-numeric:tabular-nums}

/* ---- the banner: sky, hills, the day's figures, the day picker ---- */
.top{position:relative;background:var(--sky);overflow:hidden;
  padding:14px 0 16px;isolation:isolate}
.top h1,.top .big{color:var(--text-primary)}
.top .sub,.top .cap{color:var(--text-primary)}
.scene{position:absolute;inset:0;z-index:-1;overflow:hidden}
.scene>*{position:absolute}
.scene .ridge{left:0;right:0;bottom:0;width:100%;height:46%}
.scene .r1{fill:var(--ridge1)} .scene .r2{fill:var(--ridge2)}
.scene .disc{right:9%;top:88px;width:138px;height:138px;border-radius:50%;
  background:var(--sun)}
[data-season="summer"] .scene .disc{width:176px;height:176px;top:82px}
[data-season="monsoon"] .scene .disc{width:96px;height:96px;opacity:.55}
.scene .haze{left:0;right:0;bottom:24%;height:46px;
  background:linear-gradient(transparent,color-mix(in srgb,var(--plane) 60%,transparent),transparent)}
.scene .cloud{color:color-mix(in srgb,var(--text-primary) 17%,var(--sky));
  animation:drift linear infinite alternate}
.scene .cloud svg{width:100%;height:auto}
.scene .drops{inset:0}
.scene .drops i{position:absolute;top:-12%;width:2px;border-radius:1px;
  background:linear-gradient(transparent,var(--accent));opacity:.55;
  animation:fall linear infinite}
@keyframes drift{from{transform:translateX(-24px)}to{transform:translateX(52px)}}
@keyframes fall{to{transform:translateY(560px)}}
.bar{display:flex;justify-content:space-between;align-items:flex-start;
  gap:12px 16px;flex-wrap:wrap}
.nav,.tabs{display:flex;gap:6px;flex-wrap:wrap}
.navbtn,.tabs button,.seg button,.ptabs button,.rbtn,.sk-chip,.sk-send{
  font:600 16px/1.1 var(--font-ui);min-height:44px;padding:0 16px;
  border-radius:999px;border:1px solid var(--border);
  background:var(--surface-1);color:var(--text-primary);
  display:inline-flex;align-items:center;justify-content:center;gap:6px;
  text-decoration:none}
.navbtn:hover,.ptabs button:hover,.sk-chip:hover,.seg button:hover{
  border-color:var(--accent)}
.tabs button[aria-selected="true"],.seg button[aria-pressed="true"],
.ptabs button[aria-selected="true"],.rbtn,.sk-send{
  background:var(--accent);color:var(--on-accent);border-color:var(--accent)}
.now{display:grid;gap:6px 28px;padding:20px 0 18px;max-width:760px}
@media(min-width:640px){.now{grid-template-columns:auto 1fr;align-items:end}}
.big{font:800 clamp(52px,11vw,84px)/.95 var(--font-display);
  display:flex;align-items:baseline;gap:18px;white-space:nowrap}
.big span+span{font-size:.5em;opacity:.8}
.big small{display:block;font:600 16px/1.3 var(--font-ui);margin-top:4px}
.say .dayname{font:700 19px/1.25 var(--font-ui)}
.say .verdict{font-size:17px;line-height:1.45;max-width:46ch}
.days{display:grid;gap:6px;grid-template-columns:repeat(7,minmax(0,1fr))}
.days.wk{grid-template-columns:repeat(8,minmax(0,1fr))}
.days button{background:var(--surface-1);border:2px solid transparent;
  border-radius:12px;padding:9px 6px;text-align:center;min-height:92px;
  font-family:var(--font-ui);display:grid;align-content:start;gap:1px}
.days button:hover{border-color:var(--axis)}
.days button[aria-pressed="true"]{background:var(--accent);
  color:var(--on-accent)}
.days .d{font-weight:700;font-size:17px;line-height:1.15}
.days .dt{font-size:14px;line-height:1.2;opacity:.85}
.days .hl{font-weight:700;font-size:18px;line-height:1.3;
  font-variant-numeric:tabular-nums}
.days .hl i{font-style:normal;font-weight:500;opacity:.8}
.days .tg{font-size:14px;line-height:1.15;font-weight:600}
@media(max-width:640px){
  .days,.days.wk{gap:4px}
  .days button{padding:8px 1px;min-height:84px;border-radius:9px}
  .days .d{font-size:15px} .days .dt{font-size:13px}
  .days .hl{font-size:15px;display:grid;line-height:1.15}
  .days .tg{display:none}
  .days.wk{grid-template-columns:repeat(7,minmax(0,1fr))}
  .days.wk button:first-child{grid-column:1/-1;min-height:44px;
    display:flex;gap:8px;justify-content:center;align-items:center}
}

/* ---- strips under the banner ---- */
.strip{background:var(--surface-1);border:1px solid var(--border);
  border-radius:var(--radius);padding:12px 16px;margin-top:12px;
  display:flex;gap:10px 14px;align-items:center;flex-wrap:wrap}
.strip p{flex:1 1 320px;font-size:15px}
.live{width:10px;height:10px;border-radius:50%;background:var(--good);flex:none}
.rmsg{font-size:14px;color:var(--text-secondary);flex:1 1 220px}

/* ---- alerts: a title each, the reasoning one tap away ---- */
.alerts{display:grid;gap:8px;margin-top:12px}
@media(min-width:900px){.alerts{grid-template-columns:1fr 1fr;align-items:start}}
details.al{background:var(--surface-1);border:1px solid var(--border);
  border-radius:var(--radius)}
summary{cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}
.al>summary{display:flex;gap:10px;align-items:center;padding:10px 14px;
  min-height:52px;font-weight:600;font-size:15.5px;line-height:1.35}
.al>summary::after,.more>summary::after{content:'+';margin-left:auto;flex:none;
  font:600 22px/1 var(--font-ui);color:var(--muted)}
.al[open]>summary::after,.more[open]>summary::after{content:'\2212'}
.al .ab{padding:0 14px 14px;font-size:15px;color:var(--text-secondary)}
.tag{display:inline-block;font:700 14px/1.2 var(--font-ui);padding:4px 9px;
  border-radius:6px;background:var(--raise);color:var(--text-primary);flex:none}
.a-critical .tag,.t-critical,.t-high{background:var(--critical);color:var(--surface-1)}
.a-warning .tag,.t-warning{background:var(--serious);color:var(--surface-1)}
.a-watch .tag,.t-watch,.t-moderate{background:var(--warning);color:var(--surface-1)}

/* ---- stat tiles: each one drives the chart below ---- */
.stats{display:grid;gap:10px;margin-top:16px;
  grid-template-columns:repeat(2,minmax(0,1fr))}
@media(min-width:700px){.stats{grid-template-columns:repeat(4,minmax(0,1fr))}}
.st{position:relative;text-align:left;background:var(--surface-1);
  border:2px solid var(--border);border-radius:var(--radius);
  padding:12px 14px 40px;display:grid;align-content:start;gap:2px;
  min-height:150px}
.st:hover{border-color:var(--axis)}
.st[aria-pressed="true"]{border-color:var(--accent);background:var(--raise)}
.st .l{font:600 16px/1.2 var(--font-ui);color:var(--text-secondary)}
.st .v{font:700 clamp(25px,4.4vw,34px)/1.1 var(--font-display);
  font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.st .v small{font:600 16px/1 var(--font-ui);margin-left:3px}
.st .v.w{font-size:clamp(19px,3vw,24px);line-height:1.35}
.st .n{font-size:14px;line-height:1.35;color:var(--text-secondary)}
.spark{position:absolute;left:14px;right:14px;bottom:11px;height:22px}
.spark svg{width:100%;height:100%;overflow:visible}
.spark i{position:absolute;width:9px;height:9px;border-radius:50%;
  background:var(--accent);transform:translate(-50%,-50%);
  box-shadow:0 0 0 2px var(--surface-1)}

/* ---- cards, chart ---- */
.card{background:var(--surface-1);border:1px solid var(--border);
  border-radius:var(--radius);padding:18px;margin-top:14px}
.card>:last-child{margin-bottom:0}
.g2{display:grid;gap:14px;margin-top:14px}
.g2>.card{margin-top:0}
@media(min-width:860px){.g2{grid-template-columns:repeat(2,minmax(0,1fr))}}
.chead{display:flex;gap:10px 16px;align-items:center;flex-wrap:wrap;
  margin-bottom:10px}
.chead h2{margin:0;flex:1 1 220px}
.seg{display:flex;gap:4px}
.seg button{border-radius:9px;padding:0 13px}
.read{display:flex;flex-wrap:wrap;gap:4px 18px;align-items:baseline;
  font:600 16px/1.3 var(--font-ui);min-height:48px;margin-bottom:4px}
.read .when{font-weight:700;flex:0 0 auto;min-width:88px}
.read b{font-size:19px;font-variant-numeric:tabular-nums}
.read svg{display:inline-block;width:26px;height:8px;margin-right:5px}
#plot{position:relative;width:100%;touch-action:pan-y}
#plot svg{width:100%;overflow:visible;cursor:crosshair}
.tick{font:600 14px var(--font-ui);fill:var(--muted);
  font-variant-numeric:tabular-nums}
.reflab{font:600 14px var(--font-ui);fill:var(--text-secondary)}
.gl{stroke:var(--grid);stroke-width:1}
.base{stroke:var(--axis);stroke-width:1}
.note{font-size:14px;line-height:1.5;color:var(--muted);margin-top:10px;
  max-width:86ch}

/* ---- section tabs ---- */
.ptabs{display:flex;flex-wrap:wrap;gap:6px;margin-top:22px}
.ptabs button{border-radius:10px}

/* ---- the week, a row a day ---- */
.wk7{display:grid;gap:4px}
.wkr{display:grid;gap:4px 14px;align-items:center;text-align:left;width:100%;
  grid-template-columns:92px minmax(0,1.3fr) minmax(0,1fr);
  background:none;border:2px solid transparent;border-radius:10px;padding:7px 8px;
  min-height:48px}
.wkr:hover{background:var(--raise)}
.wkr[aria-pressed="true"]{border-color:var(--accent)}
.wkr .dn{white-space:nowrap;font:700 16px/1.2 var(--font-ui)}
.wkr .wt{font-size:14.5px;line-height:1.4;color:var(--text-secondary)}
.rng{display:grid;grid-template-columns:36px 1fr 36px;gap:8px;align-items:center;
  font:700 16px/1 var(--font-ui);font-variant-numeric:tabular-nums}
.rng span:first-child{text-align:right;color:var(--muted)}
.trk{position:relative;height:12px;border-radius:6px;background:var(--raise)}
.trk i{position:absolute;top:0;bottom:0;border-radius:6px;background:var(--accent)}
.trk u{position:absolute;top:-4px;bottom:-4px;width:2px;background:var(--text-primary)}
@media(max-width:640px){
  .wkr{grid-template-columns:88px minmax(0,1fr)}
  .wkr .wt{grid-column:1/-1}
}

/* ---- bars, dots, matrices ---- */
.cols{display:flex;gap:2px;align-items:flex-end;height:190px;margin:6px 0 4px}
.cols>*{flex:1 1 0;display:flex;flex-direction:column;justify-content:flex-end;
  align-items:center;height:100%;background:none;border:0;padding:0;
  font:600 14px/1.2 var(--font-ui);color:var(--text-primary)}
.cols i{display:block;width:min(100%,46px);border-radius:4px 4px 0 0;
  background:var(--accent);min-height:2px}
.cols.hr i{width:min(100%,24px)}
.cols .cv{font-weight:700;font-size:16px;margin-bottom:3px}
.cols .cl{color:var(--muted);margin-top:5px;min-height:18px;white-space:nowrap}
.cols .on .cl{color:var(--text-primary);text-decoration:underline;
  text-decoration-thickness:2px;text-underline-offset:4px}
.hb{display:grid;gap:8px}
.hb>div{display:grid;gap:2px 10px;align-items:center;
  grid-template-columns:minmax(96px,30%) minmax(0,1fr) auto;font-size:15px}
.hb .s{color:var(--muted);font-size:14px}
.hb .t{height:16px}
.hb .t i{display:block;height:100%;border-radius:0 4px 4px 0;min-width:2px}
.hb .q{font:700 16px/1 var(--font-ui);font-variant-numeric:tabular-nums;
  min-width:64px;text-align:right}
.hm{display:grid;gap:2px;font:600 14px/1.1 var(--font-ui)}
.hm>*{min-height:34px;display:grid;place-items:center;border-radius:4px;
  text-align:center;padding:2px}
.hm .h{color:var(--muted);min-height:24px}
.hm .c{border:1px solid var(--grid);font-variant-numeric:tabular-nums}
.pill{display:inline-flex;align-items:center;gap:7px;border-radius:999px;
  padding:3px 11px;font:600 15px/1.3 var(--font-ui);background:var(--raise)}
.pill .dot{width:10px;height:10px;border-radius:50%;flex:none;background:var(--muted)}
.s-good .dot,.s-good i{background:var(--good)}
.s-warning .dot,.s-warning i{background:var(--warning)}
.s-serious .dot,.s-serious i{background:var(--serious)}
.s-critical .dot,.s-critical i{background:var(--critical)}
.kpis{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(136px,1fr));
  margin:0 0 12px}
.kpi{background:var(--raise);border-radius:11px;padding:11px 13px}
.kpi b{display:block;font:700 23px/1.15 var(--font-display);
  font-variant-numeric:tabular-nums}
.kpi b.w{font-size:18px;line-height:1.3}
.kpi span{font-size:14px;line-height:1.35;color:var(--text-secondary);display:block}
.meter{display:flex;gap:3px;margin-top:7px}
.meter i{height:7px;flex:1;border-radius:2px;background:var(--grid)}
.meter i.on{background:var(--accent)}

/* ---- the MMR map and ranking ---- */
.mapwrap{display:grid;gap:18px}
@media(min-width:860px){.mapwrap{grid-template-columns:minmax(0,.95fr) minmax(0,1.05fr)}}
#map svg{width:100%;border-radius:10px;background:var(--raise)}
#map circle{cursor:pointer}
.mlab{font:700 14px var(--font-ui);fill:var(--text-primary);
  paint-order:stroke;stroke:var(--raise);stroke-width:4px;pointer-events:none}
.rk{display:grid;gap:2px}
.rk button{display:grid;gap:3px 10px;align-items:center;width:100%;
  grid-template-columns:24px minmax(96px,34%) minmax(0,1fr) auto;
  background:none;border:0;border-radius:8px;padding:4px 6px;min-height:44px;
  text-align:left;font-size:15px}
.rk button:hover,.rk button[aria-pressed="true"]{background:var(--raise)}
.rk .i{color:var(--muted);font:600 14px var(--font-ui)}
.rk .q{font:700 17px/1 var(--font-ui);font-variant-numeric:tabular-nums;
  text-align:right;min-width:52px}
.rk .pl{position:relative;height:14px}
.rk .pl::before{content:'';position:absolute;left:0;right:0;top:6px;height:2px;
  background:var(--grid)}
.rk .pl i{position:absolute;top:4px;height:6px;border-radius:3px;
  background:var(--seq-400)}
.rk .pl u{position:absolute;top:1px;width:12px;height:12px;border-radius:50%;
  background:var(--accent);transform:translateX(-50%);
  box-shadow:0 0 0 2px var(--surface-1)}

@media (min-width:700px){.rk button{min-height:36px}}
.kpi b small{font-size:.62em}
.dtile{display:flex;flex-direction:column;justify-content:flex-start}
.belts,.arrs{margin-top:12px}
@media (min-width:900px){
  .mapwrap #map{position:sticky;top:12px;align-self:start}
  .card .radimg{float:left;width:46%;margin:4px 24px 14px 0}
  .more .radimg{float:none}
  .belts,.arrs,.radimg~h3,.radimg~details{clear:both}
}

/* phone sky: the sun clears the buttons */
@media (max-width:640px){
  .scene .disc,[data-season] .scene .disc{width:92px;height:92px;top:148px;right:7%}
  .strip p{flex:1 1 0}
}

/* ---- tables, quotes, expanders ---- */
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:15px}
th{text-align:left;font:600 15px/1.3 var(--font-ui);color:var(--muted);
  padding:7px 9px;border-bottom:2px solid var(--axis)}
td{padding:8px 9px;border-bottom:1px solid var(--grid);vertical-align:top}
tr:last-child td{border-bottom:0}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.quote,.rwarn,.rhow,.warn{font-size:14px;line-height:1.55;
  color:var(--text-secondary);margin:10px 0 0;max-width:86ch}
.warn,.burst,.beltsnote{background:var(--raise);border-radius:10px;
  padding:11px 13px;font-size:15px;line-height:1.5;margin:12px 0 0}
.more{border-top:1px solid var(--grid);margin-top:14px}
.more>summary{display:flex;align-items:center;gap:10px;min-height:46px;
  font:600 16px/1.3 var(--font-ui)}
.more>div,.more>p{font-size:15px;color:var(--text-secondary);max-width:86ch}
.more>div{padding-bottom:8px} .more p+p{margin-top:9px}
.pt{font-size:15px;color:var(--text-secondary);margin-top:6px;max-width:80ch}
.rhead{font-size:16px;line-height:1.5;margin:0 0 10px;max-width:80ch}
.lk{display:block;padding:10px 0;min-height:44px;border-bottom:1px solid var(--grid);
  text-decoration:none;color:inherit}
.lk:last-child{border-bottom:0}
.lk b{color:var(--accent);text-decoration:underline;text-underline-offset:3px}
.lk span{display:block;font-size:14px;color:var(--text-secondary)}
.apts{margin:10px 0 0;padding-left:20px;font-size:14.5px}
.apts li{margin-bottom:6px}
footer{color:var(--muted);font-size:14px;margin-top:26px;max-width:90ch}

/* ---- rain and radar ---- */
.belts,.arrs,.regs,.bas{display:grid;gap:8px;
  grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr))}
.belt,.arr,.reg,.basin,.rcard{background:var(--raise);border-radius:11px;
  padding:11px 13px;font-size:15px;line-height:1.45}
.basin{padding:15px 16px}
.bname,.an,.rgn,.rname{font:700 16px/1.25 var(--font-ui);margin-bottom:2px}
.bsent,.ad,.rgp,.rgm,.amods{font-size:14.5px;color:var(--text-secondary)}
.amods{display:block}
.av,.rgw{font:700 18px/1.3 var(--font-ui)}
.b-raining .bname::before,.a-now .an::before,.b-arriving .bname::before{
  content:'';display:inline-block;width:9px;height:9px;border-radius:50%;
  background:var(--critical);margin-right:7px}
.b-arriving .bname::before{background:var(--warning)}
.hstrip{display:flex;align-items:center;gap:5px;margin-top:8px;flex-wrap:wrap}
.hcell{min-width:48px;text-align:center;border-radius:7px;padding:4px 6px;
  background:var(--surface-1);font-family:var(--font-ui)}
.hval{font-weight:700;font-size:16px;font-variant-numeric:tabular-nums}
.hlab,.hunit{font-size:13px;color:var(--muted)}
.hcell.h2,.hcell.h3,.hcell.h4{background:var(--accent);color:var(--on-accent)}
.hcell.h2 .hlab,.hcell.h3 .hlab,.hcell.h4 .hlab{color:inherit}
.harrow{color:var(--muted)}
.radimg{margin:12px 0}
.radimg img,.radar img{display:block;width:100%;height:auto;border-radius:11px}
.radimg img,.dbzbar,.dbzticks{max-width:640px}
.radimg figcaption,.radar figcaption,.ranim figcaption{font-size:14px;
  color:var(--text-secondary);margin-top:6px}
.dbzbar{height:10px;border-radius:5px;margin-top:8px}
.dbzticks{display:flex;justify-content:space-between;font-size:13px;
  color:var(--text-secondary);margin-top:3px}
.radarbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;
  font-size:14.5px;color:var(--text-secondary);margin:12px 0}
.rdot{width:10px;height:10px;border-radius:50%;background:var(--muted)}
.rdot.live{background:var(--good)} .rdot.dead{background:var(--critical)}
.radar{display:grid;gap:14px}
@media(min-width:700px){.radar{grid-template-columns:1fr 1fr}
  .rgrid{grid-template-columns:1fr 1fr}}
.radar figure,.ranim,.radimg{margin-inline:0}
.radar-fallback{grid-column:1/-1;background:var(--raise);border-radius:11px;
  padding:14px 16px;font-size:15px}
.rgrid{display:grid;gap:10px}
.rcard ul{margin:6px 0;padding-left:19px}
.ranim{margin:10px 0}
.ranim svg{width:100%;height:auto;color:var(--text-primary)}
.ral{font-size:15px;fill:currentColor}
@media(max-width:700px){.ral{font-size:27px}}
.rbelt{opacity:.6} .rbelt.lit{opacity:1;font-weight:700}
.rcell ellipse{fill:var(--accent);opacity:.6}
.rcell{animation:rdrift linear infinite;transform-box:fill-box;
  transform-origin:50% 50%}
.rcell.rc2{animation-delay:-2.4s} .rcell.rc3{animation-delay:-4.9s}
@keyframes rdrift{0%{transform:translateX(20px) scaleY(.75);opacity:0}
  12%{opacity:.95}62%{transform:translateX(430px) scaleY(1.05);opacity:.95}
  86%{transform:translateX(560px) scaleY(1.7);opacity:.8}
  100%{transform:translateX(650px) scaleY(.5);opacity:0}}
.qs{padding-left:22px;font-size:15px} .qs li{margin-bottom:10px}
.qaa{color:var(--text-secondary)}
.srcline{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.srctag{font:700 15px/1.2 var(--font-ui);padding:6px 11px;border-radius:8px;
  background:var(--accent);color:var(--on-accent)}
.src-thunder{background:var(--warning);color:var(--surface-1)}
.srcwind{font-size:14px;color:var(--muted)}

/* ---- score, week summary, drivers, upstream ---- */
.tkey,.skey{display:flex;gap:16px;flex-wrap:wrap;font-size:14px;
  color:var(--text-secondary);margin:10px 0 6px}
.tkey i,.skey i{display:inline-block;width:12px;height:12px;border-radius:3px;
  margin-right:6px;vertical-align:-1px}
.k-f,.tf,.kfc{background:var(--accent)}
.k-o,.to{background:var(--good)}
.k-p,.to.tp,.kobs{background:var(--muted)}
.tstrip{display:flex;gap:4px;align-items:flex-end;overflow-x:auto}
.tday{flex:1 0 24px;text-align:center}
.tbars{height:58px;display:flex;align-items:flex-end;justify-content:center;gap:2px}
.tbars .tf,.tbars .to{width:9px;border-radius:3px 3px 0 0}
.tday.bad .to{background:var(--critical)}
.tlab,.slab{font-size:13px;color:var(--muted);margin-top:4px}
.sstrip{display:flex;gap:6px;align-items:flex-end;margin:12px 0 4px}
.sday{flex:1;text-align:center}
.sbarwrap{height:78px;display:flex;align-items:flex-end;justify-content:center}
.sbar{width:100%;max-width:34px;border-radius:4px 4px 0 0;background:var(--accent)}
.sday.obs .sbar{background:var(--muted)}
.sval{font:700 15px/1.2 var(--font-ui);margin-top:4px}
.sbig{font-size:16.5px;font-weight:600}
.dgrid{display:grid;gap:10px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.dtile{text-align:left;background:var(--raise);border:2px solid transparent;
  border-radius:11px;padding:12px 13px;min-height:44px}
button.dtile:hover,.dtile.sel{border-color:var(--accent)}
.dname{font:600 15px/1.2 var(--font-ui);color:var(--text-secondary)}
.dval{font:700 19px/1.3 var(--font-display)}
.dsub{font-size:14px;line-height:1.4;color:var(--text-secondary)}
.dspark{width:100%;height:22px;margin-top:7px;color:var(--accent)}
.dtext{margin-top:12px;font-size:15px;color:var(--text-secondary);min-height:24px}
.windybox{background:var(--raise);border-radius:11px;padding:18px;text-align:center}
.wmsg{font-size:14.5px;color:var(--text-secondary);margin-top:10px}
#windy{width:100%;height:420px;border-radius:10px;overflow:hidden;margin-top:12px}
.syn{font-size:15px;color:var(--text-secondary)}

/* ---- Sam ---- */
.sk-head{display:flex;align-items:center;gap:12px}
.sk-av{width:42px;height:42px;border-radius:50%;background:var(--accent);
  color:var(--on-accent);display:grid;place-items:center;flex:none;
  font:700 19px/1 var(--font-display)}
.sk-name{font:700 17px/1.2 var(--font-display)}
.sk-role{font-size:14px;color:var(--muted)}
.sk-log{max-height:360px;overflow-y:auto;margin:14px 0 12px;display:flex;
  flex-direction:column;gap:9px}
.sk-msg{max-width:88%;padding:10px 14px;border-radius:14px;font-size:15px;
  line-height:1.5;white-space:pre-wrap;overflow-wrap:anywhere}
.sk-q{align-self:flex-end;background:var(--accent);color:var(--on-accent)}
.sk-a{align-self:flex-start;background:var(--raise)}
.sk-form{display:flex;gap:8px}
.sk-in{flex:1;background:var(--plane);border:1px solid var(--axis);
  border-radius:999px;padding:0 16px;font-size:16px;min-height:46px}
.sk-chips{display:flex;gap:7px;flex-wrap:wrap;margin-top:11px}
.sk-chip{font-size:15px;padding:0 13px;background:var(--raise)}

#tip{position:fixed;pointer-events:none;opacity:0;background:var(--text-primary);
  color:var(--surface-1);border-radius:8px;padding:7px 11px;font-size:14px;
  line-height:1.4;z-index:50;max-width:280px}
@media(prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none!important;transition:none!important}
  .scene .drops{display:none}
  .rcell{transform:translateX(300px)}
}
@media(prefers-reduced-motion:no-preference){
}
</style>
</head>
<body>
<div id="app"></div>
<div id="tip"></div>

<script>
const DAILY = __DATA__;
const WEEKLY = __WEEKLY__;      /* null on the standalone single-view pages */
const LINKS = __LINKS__;
const MLINKS = __MLINKS__;
/* Sam's notes - the explanations behind the forecast. See samkb.py. */
const SAM_KB = __SAMKB__;
let D = DAILY;                  /* the view currently on screen */
let VIEW = DAILY.page === 'weekly' ? 'week' : 'today';

/* ---------- theme ---------- */
/* localStorage throws outright on an opaque origin (data: URLs, some file://
   setups, private browsing). Unguarded, that exception kills the whole script
   before anything renders and the page comes up blank - so every access is
   wrapped and the theme simply falls back to the OS setting. */
function storeGet(k){ try { return localStorage.getItem(k); } catch (e) { return null; } }
function storeSet(k, v){ try { localStorage.setItem(k, v); } catch (e) { /* no-op */ } }

/* The season's colours are the look of this page, so it opens in daylight
   whatever the device is set to; the button switches to the night version and
   is remembered. Inside claude.ai the host's own theme is followed instead. */
const saved = storeGet('wx-theme') || (DAILY.artifact ? null : 'light');
if (saved) document.documentElement.setAttribute('data-theme', saved);

/* ---------- which season colours the page -------------------------------
   Sky blue in winter, dark grey in the monsoon, yellow under clear skies.
   Python sends the diagnosed season. In the months between, conditions
   decide: a wet day is the monsoon's grey, a clear one is summer's yellow. */
function seasonKey(){
  const p = [D, DAILY, WEEKLY].find(x => x && x.seasonKey);
  if (p) return p.seasonKey;
  const s = String(D.season || '').toLowerCase();          // older payloads
  return /winter/.test(s) ? 'winter' : /southwest/.test(s) ? 'monsoon'
       : /pre-/.test(s) ? 'pre_monsoon' : 'post_monsoon';
}
function wetToday(){
  if (D.page !== 'weekly') return (D.rainMedian || 0) >= 2.5 || (D.probability || 0) >= 50;
  const home = places().find(p => p.home);
  const r = home && home.days[0] && home.days[0].rain;
  return !!r && r[0] >= 2.5;
}
function season(){
  const k = seasonKey();
  if (k === 'winter' || k === 'monsoon') return k;
  return wetToday() ? 'monsoon' : 'summer';
}
function applyMood(){
  document.documentElement.setAttribute('data-season', season());
}
function toggleTheme(){
  const cur = document.documentElement.getAttribute('data-theme')
    || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  const next = cur === 'dark' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', next);
  storeSet('wx-theme', next);
}

/* ---------- helpers ---------- */
const esc = s => String(s ?? '').replace(/[&<>"]/g, c =>
  ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
/* Sub-points describe ONE event's possible resolutions. They arrive with
   **bold** markers; escape first, then promote only that marker, so nothing
   else in the string can become markup. */
const subList = pts => (pts && pts.length)
  ? `<ul class="apts">` + pts.map(t =>
      `<li>${esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')}</li>`
    ).join('') + `</ul>`
  : '';
const nn = v => (v === null || v === undefined) ? '--' : v;

const tip = document.getElementById('tip');
function showTip(e, text){
  tip.textContent = text; tip.style.opacity = 1;
  const r = tip.getBoundingClientRect();
  let x = e.clientX + 14, y = e.clientY - r.height - 10;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 14;
  if (y < 8) y = e.clientY + 18;
  tip.style.left = x + 'px'; tip.style.top = y + 'px';
}
function hideTip(){ tip.style.opacity = 0; }

/* ---------- small charts, drawn as HTML so their text stays readable at any
   width. Each takes the same row shape: {v, label, tip, fill}. ---------- */
const fmt1 = v => v >= 10 ? v.toFixed(0) : v.toFixed(1);

function columns(rows, opts){
  const max = Math.max(opts.max || 0, ...rows.map(r => r.v), 0.1);
  const peak = rows.reduce((a, b) => b.v > a.v ? b : a, rows[0] || {v:0});
  return `<div class="cols hr" role="img" aria-label="${esc(opts.aria || '')}">
    ${rows.map(r => `<div data-tip="${esc(r.tip)}">
      <span class="cv">${r === peak && r.v > 0 ? fmt1(r.v) : ''}</span>
      <i style="height:${(r.v / max * 78).toFixed(1)}%${r.fill ? `;background:${r.fill}` : ''}"></i>
      <span class="cl">${esc(r.label || '')}</span></div>`).join('')}</div>`;
}

function hbars(rows, opts){
  const max = Math.max(...rows.map(r => r.v), 0.1);
  return `<div class="hb" role="img" aria-label="${esc(opts.aria || '')}">
    ${rows.map(r => `<div data-tip="${esc(r.tip)}">
      <span>${esc(r.label)}${r.sub ? ` <span class="s">${esc(r.sub)}</span>` : ''}</span>
      <span class="t"><i style="width:${(r.v / max * 100).toFixed(1)}%;background:${r.fill || 'var(--accent)'}"></i></span>
      <span class="q">${esc(r.valLabel)}</span></div>`).join('')}</div>`;
}

function heatmap(days, parts, cells, opts){
  const max = Math.max(...cells.flat(), 0.1);
  return `<div class="scroll"><div class="hm" role="img" aria-label="${esc(opts.aria || '')}"
      style="grid-template-columns:86px repeat(${days.length},minmax(38px,1fr))">
    <span class="h"></span>${days.map(d => `<span class="h">${esc(d)}</span>`).join('')}
    ${parts.map((p, r) => `<span class="h">${esc(p)}</span>` + days.map((d, c) => {
      const v = cells[r][c] || 0, t = v / max;
      const bg = v <= 0.05 ? 'none'
        : `color-mix(in oklab,var(--accent) ${Math.round(14 + t * 86)}%,var(--surface-1))`;
      return `<span class="c" style="background:${bg}${t > 0.55 ? ';color:var(--on-accent)' : ''}"
        data-tip="${esc(d + ' ' + p + ' — ' + v.toFixed(1) + ' mm')}">${v <= 0.05 ? '' : fmt1(v)}</span>`;
    }).join('')).join('')}</div></div>`;
}

function meter(rank){
  let s = '<div class="meter">';
  for (let i = 1; i <= 5; i++) s += `<i class="${i <= rank ? 'on' : ''}"></i>`;
  return s + '</div>';
}

const more = (title, body) => body
  ? `<details class="more"><summary>${esc(title)}</summary><div>${body}</div></details>` : '';
const pill = (tone, text) =>
  `<span class="pill ${tone}"><span class="dot"></span>${esc(text)}</span>`;
const kpi = (v, text, word) =>
  `<div class="kpi"><b${word ? ' class="w"' : ''}>${v}</b><span>${text}</span></div>`;

/* ---------- what is selected ---------- */
const S = {day:0, tile:null, span:'day', table:false, panel:null, at:null};
const W = {day:-1, tile:'low', zone:'all', place:null, panel:null};

const dashDays = () => (D.dash && D.dash.days) || [];
const places = () => (D.dash && D.dash.places) || [];
/* "1 Jan" + "Fri" -> "Fri 01 Jan", the label every other list in the payload
   uses, so a day can be looked up in any of them. */
const dayLab = d => d.dow + ' ' + d.date.padStart(6, '0');
const forDay = (list, d) => (d && d.date && (list || []).find(x => x.day === dayLab(d))) || null;
const has = v => v !== null && v !== undefined;
const deg = v => has(v) ? Math.round(v) + '°' : '–';
const span = (s, u) => !s || s[1] === null ? ''
  : Math.round(s[1]) === Math.round(s[2]) ? `models agree on ${Math.round(s[1])}${u}`
  : `models ${Math.round(s[1])}–${Math.round(s[2])}${u}`;

/* The date in India, whatever the reader's own clock says. */
function istToday(){
  return new Date(Date.now() + 5.5 * 3600e3).toISOString().slice(0, 10);
}
function startDay(){
  const i = dashDays().findIndex(d => d.iso === istToday());
  return i < 0 ? 0 : i;
}

/* ---------- the banner's picture ---------------------------------------
   The flat-topped hills east of Kalyan under the season's sky. Rain falls in
   it only on a day the models give rain. */
function cloudSvg(){
  return `<svg viewBox="0 0 130 66" aria-hidden="true"><path fill="currentColor"
    d="M18 62 Q18 44 34 42 Q39 25 58 26 Q74 20 84 34 Q104 33 106 50 Q120 52 118 62 Z"/></svg>`;
}
function buildSky(){
  const sky = document.getElementById('sky');
  if (!sky) return;
  const s = season();
  let wet = 0;
  if (D.page === 'weekly'){
    const home = places().find(p => p.home);
    wet = home ? Math.max(0, ...(W.day < 0 ? home.days : [home.days[W.day]])
      .map(x => x.rain ? x.rain[0] : 0)) : 0;
  } else {
    const d = dashDays()[S.day];
    wet = d && d.rain ? d.rain[0] : (D.rainMedian || 0);
  }
  const clouds = wet >= 2.5 ? 6 : s === 'monsoon' ? 5 : 2;
  let h = '<div class="disc"></div>';
  for (let i = 0; i < clouds; i++){
    h += `<div class="cloud" style="width:${150 + (i * 53) % 130}px;left:${clouds > 2 ? (i * 37 + 30) % 96 : 62 + i * 23}%;
      top:${6 + (i * 29) % 74}px;animation-duration:${26 + i * 7}s">${cloudSvg()}</div>`;
  }
  if (wet >= 2.5){
    const n = wet >= 64.5 ? 110 : wet >= 15.6 ? 70 : 34;
    h += '<div class="drops">' + Array.from({length:n}, (_, i) =>
      `<i style="left:${(i * 61.8) % 100}%;height:${12 + i % 13}px;
        animation-duration:${(0.7 + (i % 7) * 0.09).toFixed(2)}s;
        animation-delay:-${((i * 0.37) % 1.3).toFixed(2)}s"></i>`).join('') + '</div>';
  }
  h += `<svg class="ridge" viewBox="0 0 1200 160" preserveAspectRatio="none" aria-hidden="true">
    <path class="r1" d="M0 160V92L90 72 170 90 250 46 262 40 318 40 336 62 410 70 520 96
      640 64 704 24 716 18 760 18 778 50 860 78 960 60 1040 34 1092 34 1200 80V160Z"/></svg>`;
  if (s === 'winter') h += '<div class="haze"></div>';
  h += `<svg class="ridge" viewBox="0 0 1200 160" preserveAspectRatio="none" aria-hidden="true">
    <path class="r2" d="M0 160V122L140 108 260 124 420 100 560 126 700 112 830 128 980 104
      1090 120 1200 108V160Z"/></svg>`;
  sky.innerHTML = h;
}

/* ---------- the main chart ---------------------------------------------
   One line per model - never their mean - on one axis. The readout above it
   is the legend and the tooltip at once: it names each line and gives its
   value at the hour under the pointer, so nothing is hidden behind a hover
   that a thumb cannot make. */
const DASHES = ['', '7 4', '2 4'];
const CH = {
  temp: {t:'Temperature', u:'°C', dp:1,
    n:'Three models, never averaged. Dashed marks show the normal high and low for the date, from ten years of ERA5.'},
  feels: {t:'Feels like', u:'°C', dp:1, refs:[[41, "IMD's danger band, 41°"]],
    n:'Heat index: temperature and humidity in the shade. Direct sun makes it worse, a sea breeze takes some back.'},
  gust: {t:'Wind gusts', u:' kmph', dp:0, zero:true, refs:[[35, "IMD's advisory, 35 kmph"]],
    n:'The strongest gust in each hour. A squall under a thunderstorm can beat any of these.'},
  gap: {t:'Air to dew point gap', u:'°C', dp:1, zero:true, refs:[[2.2, 'mist'], [1, 'fog']], low:true,
    n:'How far the air is from saturation. Fog needs about 1° or less, with light wind and a clear sky; mist about 2.2°. GFS runs dry at dawn here and ICON runs damp, so look at who is saying it.'},
  rain: {t:'Rain rate', u:' mm/h', dp:1, zero:true, min:2,
    n:'A 25 km grid spreads a shower over the whole box, so a short burst can be far heavier than this line.'},
  rh: {t:'Humidity', u:'%', dp:0, fix:[0, 100], n:'Relative humidity two metres above the ground.'},
  pm25: {t:'Fine particles, PM2.5', u:' µg/m³', dp:0, zero:true, one:'CAMS model', refs:[[60, "India's 24-hour limit, 60"]],
    n:'Modelled on a grid about 40 km wide, not read from a station. One roadside or one fire will not show.'},
};
const keyLine = i => `<svg viewBox="0 0 26 8" aria-hidden="true"><path d="M0 4H26"
  stroke="var(--m${i + 1})" stroke-width="3" stroke-dasharray="${DASHES[i]}"/></svg>`;

function chartSeries(metric){
  const H = D.dash.hours, c = CH[metric];
  if (c.one) return [{name:c.one, v:H[metric] || []}];
  return (H[metric] || []).map((v, i) => ({name:H.models[i], v}));
}
function hourLab(i){
  const d = dashDays()[Math.floor(i / 24)];
  const hh = String(i % 24).padStart(2, '0') + ':00';
  return d ? d.dow + ' ' + hh : hh;
}
function setRead(metric, ser, i, why){
  const el = document.getElementById('read'), c = CH[metric];
  if (el) el.innerHTML = `<span class="when">${esc(hourLab(i))}${why
      ? `<br><span class="muted">${esc(why)}</span>` : ''}</span>` +
    ser.map((s, k) => `<span>${keyLine(k)}${esc(s.name)}
      <b>${has(s.v[i]) ? s.v[i].toFixed(c.dp) + esc(c.u) : 'no data'}</b></span>`).join('');
}

function drawChart(){
  const box = document.getElementById('plot');
  if (!box || !D.dash || !D.dash.hours) return;
  const metric = tiles().find(t => t.id === S.tile).metric;
  const c = CH[metric], H = D.dash.hours, ser = chartSeries(metric);
  const from = S.span === 'day' ? S.day * 24 : 0;
  const to = S.span === 'day' ? Math.min(H.n - 1, from + 24) : H.n - 1;
  const d = dashDays()[S.day];
  document.getElementById('ctitle').textContent =
    c.t + (S.span === 'day' ? ', ' + d.dow + ' ' + d.date : ', all seven days');
  document.getElementById('cnote').textContent = c.n;
  if (S.table){ box.innerHTML = chartTable(ser, c, from, to); return; }

  const vals = ser.flatMap(s => s.v.slice(from, to + 1)).filter(has);
  if (!vals.length){ box.innerHTML = '<p class="sub">No data for this day.</p>'; return; }
  const W0 = Math.max(260, box.clientWidth), H0 = W0 < 560 ? 230 : 290;
  const PL = 38, PR = 10, PT = 24, PB = 26;

  const refs = (c.refs || []).slice();
  if (metric === 'temp' && S.span === 'day'){
    const th = D.thermal && D.thermal.days && forDay(D.thermal.days, d);
    if (th && has(th.depMax)) refs.push([th.tmax - th.depMax, 'normal high']);
    if (th && has(th.depMin)) refs.push([th.tmin - th.depMin, 'normal low']);
  }
  let lo = c.fix ? c.fix[0] : c.zero ? 0 : Math.min(...vals);
  let hi = c.fix ? c.fix[1] : Math.max(...vals, c.min || 0);
  // A reference line earns its place only when the data comes near it.
  const near = refs.filter(r => r[0] <= hi + (hi - lo) * 0.45 && r[0] >= lo - (hi - lo) * 0.45);
  if (!c.fix){
    near.forEach(r => { hi = Math.max(hi, r[0]); if (!c.zero) lo = Math.min(lo, r[0]); });
    const raw = (hi - lo) || 1;
    const step = [0.5, 1, 2, 5, 10, 20, 50, 100].find(s => raw / s <= 5) || 200;
    lo = c.zero ? 0 : Math.floor(lo / step) * step;
    hi = Math.ceil((hi + raw * 0.03) / step) * step;
  }
  const step = c.fix ? 25 : [0.5, 1, 2, 5, 10, 20, 50, 100].find(s => (hi - lo) / s <= 6) || 200;
  const X = i => PL + (i - from) / (to - from) * (W0 - PL - PR);
  const Y = v => H0 - PB - (v - lo) / (hi - lo) * (H0 - PT - PB);

  let g = '';
  for (let v = lo; v <= hi + 1e-6; v += step)
    g += `<line class="gl" x1="${PL}" x2="${W0 - PR}" y1="${Y(v)}" y2="${Y(v)}"/>
      <text class="tick" x="${PL - 7}" y="${Y(v) + 5}" text-anchor="end">${+v.toFixed(1)}</text>`;
  if (S.span === 'day'){
    const every = W0 < 560 ? 6 : 3;
    for (let i = from; i <= to; i += every)
      g += `<text class="tick" x="${X(i)}" y="${H0 - 7}" text-anchor="${
        i === from ? 'start' : i === to ? 'end' : 'middle'}">${String((i - from) % 24).padStart(2, '0')}:00</text>`;
  } else dashDays().forEach((q, k) => {
    g += `<line class="${k ? 'gl' : 'base'}" x1="${X(k * 24)}" x2="${X(k * 24)}" y1="${PT}" y2="${H0 - PB}"/>
      <text class="tick" x="${X(k * 24 + 12)}" y="${H0 - 7}" text-anchor="middle">${esc(q.dow)}</text>`;
  });
  near.forEach(r => {
    g += `<line x1="${PL}" x2="${W0 - PR}" y1="${Y(r[0])}" y2="${Y(r[0])}"
        stroke="var(--text-secondary)" stroke-width="1.5" stroke-dasharray="3 5"/>
      <text class="reflab" x="${W0 - PR}" y="${Y(r[0]) - 6}" text-anchor="end">${esc(r[1])}</text>`;
  });
  const now = (Date.now() - Date.parse(H.start + ':00+05:30')) / 3600e3;
  if (now > from && now < to)
    g += `<line x1="${X(now)}" x2="${X(now)}" y1="${PT}" y2="${H0 - PB}"
        stroke="var(--text-primary)" stroke-width="1.5"/>
      <text class="reflab" x="${Math.max(PL + 14, Math.min(W0 - 24, X(now)))}" y="${PT - 8}" text-anchor="middle">now</text>`;
  // Primary model last, so it sits on top.
  for (let k = ser.length - 1; k >= 0; k--){
    let p = '', pen = false;
    for (let i = from; i <= to; i++){
      const v = ser[k].v[i];
      if (!has(v)){ pen = false; continue; }
      p += (pen ? 'L' : 'M') + X(i).toFixed(1) + ' ' + Y(v).toFixed(1);
      pen = true;
    }
    g += `<path d="${p}" fill="none" stroke="var(--m${k + 1})" stroke-width="${k ? 2 : 3}"
      stroke-linejoin="round" stroke-linecap="round" stroke-dasharray="${DASHES[k]}"/>`;
  }
  g += '<g id="cross"></g>';
  box.innerHTML = `<svg viewBox="0 0 ${W0} ${H0}" height="${H0}" tabindex="0" role="img"
    aria-label="${esc(c.t)} hour by hour. Left and right arrows move through the hours.">${g}</svg>`;

  // Rest on the hour the tile is about: the day's peak, or its low.
  const lead = ser[0].v.some((v, i) => i >= from && i <= to && has(v)) ? ser[0].v : ser[ser.length - 1].v;
  const wantLow = c.low || S.tile === 'low';
  let rest = -1;
  for (let i = from; i <= to; i++)
    if (has(lead[i]) && (rest < 0 || (wantLow ? lead[i] < lead[rest] : lead[i] > lead[rest]))) rest = i;
  const flat = Math.max(...vals) === Math.min(...vals);
  const point = (i, why) => {
    S.at = i;
    setRead(metric, ser, i, why);
    document.getElementById('cross').innerHTML =
      `<line x1="${X(i)}" x2="${X(i)}" y1="${PT}" y2="${H0 - PB}" stroke="var(--axis)"/>` +
      ser.map((s, k) => has(s.v[i]) ? `<circle cx="${X(i)}" cy="${Y(s.v[i])}" r="5"
        fill="var(--m${k + 1})" stroke="var(--surface-1)" stroke-width="2"/>` : '').join('');
  };
  point(rest, flat ? '' : wantLow ? 'lowest' : 'peak');
  const svg = box.firstElementChild;
  const at = ev => {
    const r = svg.getBoundingClientRect();
    const x = (ev.clientX - r.left) * W0 / r.width;
    point(Math.max(from, Math.min(to, Math.round(from + (x - PL) / (W0 - PL - PR) * (to - from)))));
  };
  svg.addEventListener('pointermove', at);
  svg.addEventListener('pointerdown', at);
  svg.addEventListener('keydown', ev => {
    const m = {ArrowLeft:-1, ArrowRight:1}[ev.key];
    if (!m) return;
    ev.preventDefault();
    point(Math.max(from, Math.min(to, S.at + m)));
  });
}

function chartTable(ser, c, from, to){
  const cell = v => `<td class="num">${has(v) ? v.toFixed(c.dp) : '–'}</td>`;
  const head = `<th>${S.span === 'day' ? 'Hour' : 'Day'}</th>` +
    ser.map(s => `<th class="num">${esc(s.name)}</th>`).join('');
  let rows = '';
  if (S.span === 'day'){
    for (let i = from; i <= to; i++)
      rows += `<tr><td>${esc(hourLab(i))}</td>${ser.map(s => cell(s.v[i])).join('')}</tr>`;
  } else dashDays().forEach((d, k) => {
    rows += `<tr><td>${esc(d.dow + ' ' + d.date)}</td>` + ser.map(s => {
      const v = s.v.slice(k * 24, k * 24 + 24).filter(has);
      return `<td class="num">${v.length ? Math.min(...v).toFixed(c.dp) + '–' + Math.max(...v).toFixed(c.dp) : '–'}</td>`;
    }).join('') + '</tr>';
  });
  document.getElementById('read').innerHTML =
    `<span class="muted">${S.span === 'day' ? 'Hourly values' : 'Lowest and highest each day'}, ${esc(c.u.trim())}</span>`;
  return `<div class="scroll"><table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

/* A week in 22 pixels, with the selected day marked. */
function spark(vals, at){
  const v = vals.filter(has);
  if (v.length < 2) return '';
  const lo = Math.min(...v), hi = Math.max(...v), r = (hi - lo) || 1;
  const x = i => i / (vals.length - 1) * 100;
  const y = q => hi === lo ? 50 : 92 - (q - lo) / r * 84;
  const pts = vals.map((q, i) => has(q) ? `${x(i).toFixed(1)},${y(q).toFixed(1)}` : '').filter(Boolean);
  return `<span class="spark" aria-hidden="true"><svg viewBox="0 0 100 100" preserveAspectRatio="none">
    <polyline points="${pts.join(' ')}" fill="none" stroke="var(--axis)" stroke-width="2"
      vector-effect="non-scaling-stroke"/></svg>${at >= 0 && has(vals[at])
      ? `<i style="left:${x(at)}%;top:${y(vals[at])}%"></i>` : ''}</span>`;
}

/* ---------- blocks both pages use ---------- */
function alertsHtml(){
  const A = D.alerts || [];
  if (!A.length) return `<div class="strip">${pill('s-good', 'No alerts')}
    <p>Nothing in the next seven days crosses an alert threshold here.</p></div>`;
  return `<div class="alerts">${A.map((a, i) => `<details class="al a-${esc(a.severity)}"${
      i === 0 && /critical|warning/.test(a.severity) ? ' open' : ''}>
    <summary><span class="tag">${esc(alertWord(a.label))}</span><span>${esc(a.title)}</span></summary>
    <div class="ab">${mdBold(a.body)}${subList(a.points)}</div></details>`).join('')}</div>`;
}
/* Labels arrive in capitals for the text bulletin. */
const alertWord = s => { s = String(s || 'Note').toLowerCase(); if (s === 'fyi') return 'For info'; return s.charAt(0).toUpperCase() + s.slice(1); };

function basinsHtml(){
  if (!(D.basins && D.basins.length)) return '';
  const tone = {active:'s-critical', developing:'s-warning', watch:'s-warning', quiet:'s-good'};
  const nem = D.monsoonState && D.monsoonState.state === 'northeast';
  return `<div class="card"><h2>The two seas</h2><div class="bas">` +
    D.basins.map(b => `<div class="basin">
      <div class="chead"><h3 style="margin:0;flex:1">${esc(b.basin)}</h3>${pill(tone[b.status] || 's-none', b.status)}</div>
      ${has(b.closestKm) ? `<div class="kpis" style="--raise:var(--surface-1)">
        ${kpi(b.closestKm.toLocaleString() + '<small> km</small>', 'closest to Kalyan')}
        ${kpi(b.depth + '<small> hPa</small>', 'below its surroundings')}
        ${kpi(esc(b.genesis || 'Now'), b.genesis ? 'forms' : 'already there', true)}</div>` : ''}
      ${has(b.closestKm) ? '' : `<p class="pt">${mdBold(b.headline)}</p>`}
      ${more('What it means here', `<p>${mdBold(b.detail)}</p>
        <a class="lk" href="${esc(b.windyPressure)}" target="_blank" rel="noopener"><b>Live pressure on Windy</b>
          <span>Closed isobars are the thing to look for.</span></a>
        <a class="lk" href="${esc(b.windyWind)}" target="_blank" rel="noopener"><b>Live 850 hPa wind</b>
          <span>A closed circulation shows here before the pressure field.</span></a>`)}
    </div>`).join('') + `</div>
    ${nem ? `<div class="warn">The northeast monsoon is established, so the
      <b>Bay of Bengal</b> is the sea that matters now: its moisture crosses the
      peninsula to reach us, and a Bay low tracking west is the usual way that
      rain gets far enough north to touch the MMR.</div>` : ''}
    <p class="note">ECMWF's lows in each sea. The more hPa below its surroundings, the stronger the low:
      1 to 2 is weak, 6 or more is close to a depression.</p></div>`;
}

function systemsHtml(){
  const sy = D.systems;
  if (!sy) return '';
  const motion = s => s.motion === 'unresolved' ? `seen for ${s.durationH} h, too short to say if it is moving`
    : s.motion === 'slow' ? `moves under one grid cell in ${s.durationH} h`
    : `moves ${s.movedKm.toLocaleString()} km in ${s.durationH} h`;
  return `<div class="card"><h2>Lows and storms being tracked</h2>
    ${sy.list && sy.list.length ? sy.list.map(s => `<details class="al a-x" style="margin-bottom:8px">
        <summary><span class="tag t-${esc(s.relevance)}">${esc(alertWord(s.relevance))}</span>
          <span>${esc(s.headline)}</span></summary>
        <div class="ab"><div class="kpis">
          ${kpi(s.distanceKm.toLocaleString() + ' km', 'closest approach')}
          ${kpi(Math.round(s.pressure) + ' hPa', 'lowest pressure')}
          ${kpi(esc(s.closestDay || '–'), 'when it is closest', true)}</div>
          ${mdBold(s.reasoning)}${subList(s.points)}
          <p class="note">${motion(s)}</p></div></details>`).join('')
      : `<p>${(D.basins || []).some(b => has(b.closestKm))
        ? 'The lows in the two seas above are too weak or too far away to change the weather here this week.'
        : 'No low is close enough or deep enough to change the weather here this week.'}</p>`}
    ${sy.trough ? more('The offshore trough', `<p>${esc(sy.trough)}</p>`) : ''}
    ${sy.cycloneWindow ? `<p class="warn"><b>Arabian Sea cyclone season.</b> IMD's cyclone
      bulletins are the official word; this page is not.</p>` : ''}</div>`;
}

function regionsHtml(){
  const rg = D.regions;
  if (!rg || !rg.list || !rg.list.length) return '';
  const wet = rg.list.filter(r => r.wet), dry = rg.list.filter(r => !r.wet);
  return `<div class="card"><h2>Maharashtra and its neighbours</h2>
    ${rg.lead ? `<p class="rhead"><b>${esc(rg.lead.headline)}.</b> Minimum ${rg.lead.pressure} hPa,
      closest ${rg.lead.closestKm.toLocaleString()} km from Kalyan. If its track shifts, every date below shifts too.</p>` : ''}
    ${wet.length ? `<div class="regs">${wet.map(r => `<div class="reg">
      <div class="rgn">${esc(r.short)}</div>
      <div class="rgw">${r.peakLo}–${r.peakHi} mm on ${esc(r.peakDay)}</div>
      <div class="rgp">${r.windowFrom === r.windowTo ? esc(r.windowFrom)
        : esc(r.windowFrom) + ' to ' + esc(r.windowTo)}</div>
      <div class="rgm">${Object.keys(r.perModel).map(k => `${esc(k)} ${r.perModel[k]}`).join(' · ')},
        ${r.agreement === 'close' ? 'models close' : r.agreement === 'loose' ? 'models differ' : 'models disagree badly'}</div>
      </div>`).join('')}</div>` : ''}
    ${dry.length ? `<p class="pt"><b>No meaningful rain:</b> ${dry.map(r => esc(r.short)).join(', ')}.</p>` : ''}
    <p class="note">Model totals over large areas, not places: Nagpur and Akola are 200 km apart and share a tile.</p></div>`;
}

function airHtml(){
  const A = D.aqi || [];
  if (!A.length) return `<div class="card"><h2>Air quality</h2><p>No air-quality data came through for this build.</p></div>`;
  const sel = D.page === 'weekly' ? W.day : S.day;
  const d = dashDays()[sel];
  const worst = A.reduce((x, y) => airPlan(y).v > airPlan(x).v ? y : x);
  const a = sel < 0 ? worst : d ? forDay(A, d) : A[0], p = airPlan(a);
  const max = Math.max(200, ...A.map(x => airPlan(x).v));
  const hh = v => has(v) ? String(v).padStart(2, '0') + ':00' : '–';
  return `<div class="card"><h2>Air quality for the week</h2>
    <div class="cols" id="aircols">${A.map(x => { const q = airPlan(x);
      const i = dashDays().findIndex(y => dayLab(y) === x.day);
      return `<button type="button" data-day="${i}" class="${airTone(q.cat)}${x === a ? ' on' : ''}"
        aria-label="${esc(x.day)}: ${q.v}, ${esc(q.cat)}">
        <span class="cv">${q.v}</span><i style="height:${(q.v / max * 72).toFixed(1)}%"></i>
        <span class="cl">${esc(x.day.split(' ')[0])}</span></button>`; }).join('')}</div>
    ${!a ? `<p class="warn">The air-quality model does not reach ${esc(d.long)} yet.</p>` : `<div class="kpis" style="margin-top:14px">
      ${kpi(esc(p.cat), esc(a.day) + ', ' + esc(p.note), true)}
      ${kpi(hh(a.clean), 'cleanest hour')}${kpi(hh(a.dirty), 'worst hour')}
      ${a.ozoneLed ? kpi(a.aqi, 'full model index, led by ozone') : ''}</div>`}
    <p class="note">India's national scale, 0 to 500, computed from the CAMS model on a grid about
      40 km wide. Not a station reading.</p>
    ${more('How to read this', `<p>${mdBold((a && a.sentence) || '')}</p><p>${esc(D.aqiCaveat || '')}</p>
      <p>The bars use the particulate reading wherever ozone is what drives the model's index. Ozone is
      its least reliable pollutant here, and particulates are what the official stations usually name
      in a Mumbai winter.</p>`)}</div>`;
}

function coldestHtml(){
  const c = D.coldest;
  if (!c || !c.top || !c.top.length) return '';
  const lvl = (c.level || []).map(r => r.place), lw = c.lowland;
  return `<div class="card"><h2>Coldest places this week</h2><div class="kpis">
    ${c.top.map((r, i) => kpi(r.tmin.toFixed(1) + '°',
      `<b class="w" style="font-family:var(--font-ui)">${i + 1}. ${esc(r.place)}</b>${
        r.elev >= 150 ? r.elev + ' m up, ' : ''}${esc(r.day)}<br>models ${r.lo.toFixed(1)}–${r.hi.toFixed(1)}°`)).join('')}
    ${lw ? kpi(lw.tmin.toFixed(1) + '°', `<b class="w" style="font-family:var(--font-ui)">Lowland: ${esc(lw.place)}</b>${
      esc(lw.day)}<br>models ${lw.lo.toFixed(1)}–${lw.hi.toFixed(1)}°`) : ''}</div>
    <p class="note">${lvl.length ? `${esc(lvl.join(' and '))} ${lvl.length === 1 ? 'is' : 'are'} level with number
      ${c.top.length}, within 0.3°. ` : ''}The top of the list is altitude. Valley floors run lower than a 25 km
      model shows.</p></div>`;
}

function linksHtml(){
  const L = l => `<a class="lk" href="${esc(l.url)}" target="_blank" rel="noopener">
    <b>${esc(l.title)}</b><span>${esc(l.why)}</span></a>`;
  return `<div class="g2"><div class="card"><h2>Check it on Windy</h2>${LINKS.map(L).join('')}</div>
    <div class="card"><h2>Official sources</h2>
      ${Object.entries(D.imdUrls || {}).map(([k, v]) => `<a class="lk" href="${esc(v)}" target="_blank" rel="noopener"><b>${esc(k)}</b></a>`).join('')}
      <a class="lk" href="${esc(D.tideUrl)}" target="_blank" rel="noopener"><b>Tide tables</b>
        <span>Heavy rain near high tide floods far worse. Tide times are never estimated here.</span></a>
      ${MLINKS.length && D.page !== 'weekly' ? more('Compare the models one at a time', MLINKS.map(L).join('')) : ''}
    </div></div>`;
}

function upstreamHtml(){
  if (D.pageMode === 'weather' || !D.upstream || !D.upstream.available) return '';
  const u = D.upstream;
  return `<div class="card"><h2>Moisture on its way</h2><div class="kpis">
      ${kpi(has(u.jetSpeed) ? u.jetSpeed + ' m/s' : '–', `Somali jet, ${esc(u.jet)}${u.jetDir ? ', from the ' + esc(u.jetDir) : ''}${
        u.sourceSupports === false ? ', slackening at its source' : ''}`)}
      ${kpi(has(u.midRh) ? u.midRh + '%' : '–', `humidity a few km up: ${esc(u.dry)}${u.advection ? ', ' + esc(u.advection) : ''}`)}</div>
    ${u.week && u.week.length > 1 ? columns(u.week.map(d => ({v:d.jetSpeed || 0, label:dayShort(d.day),
      tip:`${dayShort(d.day)}: ${has(d.jetSpeed) ? d.jetSpeed + ' m/s' : 'no data'}, ${d.jet}`})),
      {aria:'Somali jet strength through the week'}) : ''}
    <p class="note">Jet strength in m/s. A strong jet under dry air aloft delivers less rain than its speed suggests.</p>
    ${u.reading ? more('What that means for Kalyan', `<p>${mdBold(u.reading)}</p>`) : ''}</div>`;
}

const FOOT = `<footer>An unofficial forecast for Kalyan West, Mumbai and the wider MMR. It is
  <b>not</b> an IMD product: where the two differ, IMD is the official position, and heatwave,
  cold-wave, cyclone and monsoon calls here are readings of the criteria, never declarations.
  For flooding, lightning, transport and emergencies follow IMD's warnings and local authorities.
  Days 1 and 2 are firm on the category of weather, days 3 to 5 give a trend, days 6 and 7 are a
  scenario.</footer>`;

/* ---------- drawing a section on demand ---------- */
function drawPanel(list, state){
  if (!list.some(p => p[0] === state.panel)) state.panel = list[0][0];
  document.getElementById('ptabs').innerHTML = list.map(p =>
    `<button type="button" role="tab" id="tab-${p[0]}" data-panel="${p[0]}" aria-controls="panel"
      aria-selected="${p[0] === state.panel}">${esc(p[1])}</button>`).join('');
  const el = document.getElementById('panel');
  el.setAttribute('aria-labelledby', 'tab-' + state.panel);
  el.innerHTML = list.find(p => p[0] === state.panel)[2]();
  bindWindy(); bindDrivers(); startRadar();
  // The newest day is at the right-hand end of the record.
  el.querySelectorAll('.tstrip').forEach(t => { t.scrollLeft = t.scrollWidth; });
}

/* One listener for the whole page, bound once. No inline handlers, so it
   works under a strict Content-Security-Policy. */
let wired = false;
function wire(){
  if (wired) return;
  wired = true;
  document.addEventListener('click', ev => {
    const b = ev.target.closest('button,[data-place]');
    if (!b || b.disabled) return;
    const q = b.dataset, wk = D.page === 'weekly';
    if (q.day !== undefined){
      if (+q.day < 0 && !wk) return;
      if (wk) W.day = +q.day; else S.day = +q.day;
      wk ? drawWeek() : drawDay();
    } else if (q.tile){
      if (wk){
        if (q.tile === 'air' || q.tile === 'storm'){ W.panel = q.tile; drawPanel(weekPanels(), W); jump('ptabs'); return; }
        W.tile = q.tile; drawWeek();
      } else { S.tile = q.tile; drawStats(); drawChart(); }
    } else if (q.span){ S.span = q.span; drawSeg(); drawChart(); }
    else if (q.table){ S.table = !S.table; drawSeg(); drawChart(); }
    else if (q.zone){ W.zone = q.zone; drawMap(); }
    else if (q.place){ W.place = W.place === q.place ? null : q.place; drawMap(); }
    else if (q.panel){
      (wk ? W : S).panel = q.panel;
      drawPanel(wk ? weekPanels() : dayPanels(), wk ? W : S);
      document.getElementById('tab-' + q.panel).focus();
    } else return;
    // A redraw replaces the button that was pressed; keep the keyboard on it.
    const key = ['day', 'tile', 'span', 'table', 'zone', 'place'].find(k => q[k] !== undefined);
    if (key && !document.contains(b)){
      const n = document.querySelector(`button[data-${key}="${q[key]}"]`);
      if (n) n.focus({preventScroll:true});
    }
  });
  document.addEventListener('pointermove', ev => {
    const t = ev.target.closest && ev.target.closest('[data-tip]');
    if (t) showTip(ev, t.dataset.tip); else hideTip();
  });
  let w = innerWidth;
  addEventListener('resize', () => {
    if (innerWidth === w) return;
    w = innerWidth;
    D.page === 'weekly' ? drawMap() : drawChart();
  });
}
function jump(id){
  const el = document.getElementById(id);
  if (el) el.scrollIntoView({block:'start',
    behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
}
function topHtml(title, which, days){
  return `<header class="top"><div class="scene" id="sky" aria-hidden="true"></div><div class="in">
    <div class="bar"><div><h1>${esc(title)}</h1>
      <p class="sub">Updated ${esc(D.issued)}. ${esc(D.season)}. Unofficial.</p></div>${navHtml(which)}</div>
    <div class="now" id="now" aria-live="polite"></div>
    <div class="days${days}" id="days" role="group" aria-label="Choose a day"></div></div></header>`;
}

/* ==========================================================================
   Sam - answers questions about this week's forecast.

   Runs entirely in the page against the forecast payload. No network call, no
   model: the artifact CSP blocks external hosts and the local file must work
   offline, so anything requiring a server would be dead in both places.

   The design rule that matters: Sam only ever states what is IN the data.
   Every answer is assembled from payload fields. When he cannot answer he says
   so and offers what he does hold, rather than improvising - a weather
   assistant that guesses is worse than no assistant.
   ========================================================================== */

const SK = (() => {
  const WD = ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];

  /* ---- voice -----------------------------------------------------------
     Sam reads aloud in the user's head, so he gets the cadence of someone
     answering a question rather than a database printing a row. The openers
     rotate on a hash of the question, not at random: asking the same thing
     twice should give the same reply, and a colleague who repeated himself
     differently every time would be unsettling rather than natural.
     Personality is in the framing only - never in the facts. */

  function seed(q){
    let h = 0;
    for (let i = 0; i < q.length; i++) h = ((h << 5) - h + q.charCodeAt(i)) | 0;
    return Math.abs(h);
  }
  function pickOne(list, q){ return list[seed(q) % list.length]; }

  const OPEN_RAIN = [
    "Right —", "So,", "Okay —", "Here's the picture:", "Looking at it:",
  ];
  const OPEN_GOOD = [
    "Good news —", "You're fine here —", "Nothing to worry about —",
  ];
  const OPEN_BAD = [
    "Heads up —", "Worth planning around this —", "This one needs care —",
  ];
  const OPEN_UNSURE = [
    "Honestly, this one's marginal —", "I'd hedge here —",
    "Not a confident call —",
  ];

  function opener(q, mood){
    const bank = mood === 'good' ? OPEN_GOOD
               : mood === 'bad' ? OPEN_BAD
               : mood === 'unsure' ? OPEN_UNSURE
               : OPEN_RAIN;
    return pickOne(bank, q);
  }

  /* Mood from the day itself, so the tone matches the content. */
  function moodOf(entry){
    const h = (entry.headline || '').toLowerCase();
    if (/very heavy|extremely heavy/.test(h)) return 'bad';
    if (/heavy/.test(h)) return 'bad';
    if (/^mostly dry|^dry/.test(h)) return 'good';
    if (/possible|unlikely/.test(h)) return 'unsure';
    return 'neutral';
  }

  /* Strip source citations. They belong in the written bulletin, which is the
     technical record; in conversation "Guide s12.1:" is just noise in front of
     the sentence that actually answers the question. */
  function deCite(s){
    let t = (s || '')
      // bracketed asides first: "(Guide s11.1)"
      .replace(/\s*\((?:Guide|Handbook)[^)]*\)/gi, '')
      // then inline references, longest form first
      .replace(/\b(?:Guide|Handbook)\s+Case Study\s+[A-F]\b/gi, '')
      .replace(/\b(?:Guide|Handbook)\s+Ch\.?\s*\d+(?:\/\d+)*\b/gi, '')
      .replace(/\b(?:Guide|Handbook)\s*(?:§|s)?\s*\d+(?:\.\d+)*\b/gi, '')
      // Removing a citation can strand the connector that introduced it -
      // "the orographic engine of ." - so drop a dangling preposition that is
      // now sitting immediately before punctuation or the end of the string.
      .replace(/\s+\b(?:of|in|per|from|see|via)\b\s*(?=[.,;:)]|$)/gi, '')
      .replace(/\s*:\s*(?=[.,;)]|$)/g, '')
      // A citation that introduced a clause ("...field. Guide s12.1: this...")
      // leaves its colon stranded after the previous sentence's full stop.
      .replace(/([.!?])\s*:\s*/g, '$1 ')
      .replace(/\s+([.,;:])/g, '$1')
      // ASCII arrows read as code in a chat bubble.
      .replace(/\s*->\s*/g, ' → ')
      .replace(/\s{2,}/g, ' ')
      .replace(/^[\s:—–-]+/, '')
      .trim();
    // A citation at the head of a sentence leaves the next word lowercase.
    t = t.replace(/(^|[.!?]\s+|\n)([a-z])/g, (m, pre, ch) => pre + ch.toUpperCase());
    return t;
  }

  /* Sam reads from BOTH payloads, never from D.
     D is whichever view is on screen, and it swaps when the reader taps a tab.
     Reading from it made his knowledge depend on the tab: on the MMR week view
     D has no plainWeek, so he answered "the weekend isn't inside the current
     seven-day window" while the daily payload held it all along. What he knows
     must not change based on what is being displayed. */
  function pick(key){
    const a = DAILY && DAILY[key];
    if (a && (!Array.isArray(a) || a.length)) return a;
    const b = WEEKLY && WEEKLY[key];
    if (b && (!Array.isArray(b) || b.length)) return b;
    return null;
  }

  function week(){ return pick('plainWeek') || []; }
  function areas(){ return pick('areas') || []; }
  function alerts(){ return pick('alerts') || []; }
  function thermal(){ return pick('thermal'); }
  function thermalRows(){ return pick('thermalRows') || []; }
  function systems(){ return pick('systems'); }
  function nowcast(){ return pick('nowcast'); }
  function issued(){ return pick('issued') || ''; }
  function weekendMeta(){ return pick('weekend'); }

  /* ---- dates ----------------------------------------------------------
     Every forecast entry is resolved to a real Date, and relative words are
     resolved against the reader's CLOCK, not against the array index. The
     naive version treated days[0] as "today", which is wrong the moment the
     page is a few hours old - open yesterday's build this morning and it
     cheerfully answers "today" with yesterday's forecast. */

  const MONTHS = ['january','february','march','april','may','june','july',
                  'august','september','october','november','december'];

  function midnight(d){ return new Date(d.getFullYear(), d.getMonth(), d.getDate()); }
  function today(){ return midnight(new Date()); }
  function addDays(d, n){ const x = new Date(d); x.setDate(x.getDate() + n); return x; }
  function sameDay(a, b){ return a.getTime() === b.getTime(); }

  /* Parse "Saturday 15 August" (the stored label) into a Date. The year is not
     in the label, so it is inferred from the issue date and corrected for a
     December-January rollover. */
  function parseLabel(label){
    if (!label) return null;
    const m = label.match(/(\d{1,2})\s+([A-Za-z]+)/);
    if (!m) return null;
    const dom = parseInt(m[1], 10);
    const mon = MONTHS.indexOf(m[2].toLowerCase());
    if (mon < 0) return null;
    let year = new Date().getFullYear();
    const issued = (D.issued || '').match(/(\d{4})/);
    if (issued) year = parseInt(issued[1], 10);
    let dt = new Date(year, mon, dom);
    // A window spanning New Year would otherwise land 12 months out.
    const ref = today();
    if (dt - ref > 300 * 864e5) dt = new Date(year - 1, mon, dom);
    if (ref - dt > 300 * 864e5) dt = new Date(year + 1, mon, dom);
    return dt;
  }

  function dated(){
    return week().map(d => ({ entry: d, date: parseLabel(d.day) }))
                 .filter(x => x.date);
  }

  function windowText(){
    const ds = dated();
    if (!ds.length) return 'the current forecast window';
    const f = ds[0].date, l = ds[ds.length - 1].date;
    const fmt = (x) => x.toLocaleDateString(undefined,
                        { weekday:'short', day:'numeric', month:'short' });
    return `${fmt(f)} to ${fmt(l)}`;
  }

  /* Resolve a target Date from the question, or null. */
  function targetDate(q){
    const ref = today();
    if (/\bday after tomorrow\b/.test(q)) return addDays(ref, 2);
    if (/\btomorrow\b|\btmrw\b|\btmr\b/.test(q)) return addDays(ref, 1);
    if (/\btoday\b|\btonight\b|\bthis evening\b|\bright now\b|\bnow\b/.test(q)) return ref;
    if (/\byesterday\b/.test(q)) return addDays(ref, -1);

    // "15 aug", "aug 15", "15th", "on the 15", "15/8"
    let m = q.match(/\b(\d{1,2})\s*(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)/);
    if (!m) {
      const m2 = q.match(/\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})\b/);
      if (m2) m = [m2[0], m2[2], m2[1]];
    }
    if (m){
      const dom = parseInt(m[1], 10);
      const mon = MONTHS.findIndex(x => x.startsWith(m[2]));
      if (mon >= 0){
        const hit = dated().find(x => x.date.getDate() === dom && x.date.getMonth() === mon);
        return hit ? hit.date : new Date(ref.getFullYear(), mon, dom);
      }
    }
    m = q.match(/\b(\d{1,2})\s*(?:st|nd|rd|th)\b/);
    if (m){
      const dom = parseInt(m[1], 10);
      const hit = dated().find(x => x.date.getDate() === dom);
      if (hit) return hit.date;
    }

    // Weekday name -> the occurrence inside the window.
    for (let i = 0; i < 7; i++){
      const name = WD[i].toLowerCase();
      if (new RegExp('\\b' + name + '\\b').test(q)){
        const hit = dated().find(x => x.date.getDay() === i);
        if (hit) return hit.date;
        for (let k = 1; k <= 7; k++){
          const cand = addDays(ref, k);
          if (cand.getDay() === i) return cand;
        }
      }
    }
    // Bare day-of-month as a last resort, e.g. "rain on 16".
    m = q.match(/\bon\s+(\d{1,2})\b/) || q.match(/\b(\d{1,2})\b/);
    if (m){
      const dom = parseInt(m[1], 10);
      if (dom >= 1 && dom <= 31){
        const hit = dated().find(x => x.date.getDate() === dom);
        if (hit) return hit.date;
      }
    }
    return null;
  }

  /* Entry for a date, or a structured miss explaining why. */
  function findDay(q){
    const want = targetDate(q);
    if (!want) return null;
    const ds = dated();
    const hit = ds.find(x => sameDay(x.date, want));
    if (hit) return hit.entry;
    return { _miss: true, wanted: want };
  }

  function findArea(q){
    const list = areas();
    if (!list.length) return null;
    const alias = {
      'kalyan':'kalyan_belt','dombivli':'kalyan_belt',
      'thane':'thane_belt','bhiwandi':'thane_belt',
      'colaba':'island_city','island city':'island_city','south mumbai':'island_city',
      'suburb':'suburbs','andheri':'suburbs','borivali':'suburbs','bandra':'suburbs',
      'santacruz':'suburbs','chembur':'suburbs','powai':'suburbs',
      'navi mumbai':'navi_mumbai','panvel':'navi_mumbai','vashi':'navi_mumbai',
      'badlapur':'badlapur_belt','ambernath':'badlapur_belt','karjat':'badlapur_belt',
      'vasai':'north_mmr','virar':'north_mmr','palghar':'north_mmr',
      'alibag':'south_mmr','raigad':'south_mmr',
      'matheran':'ghats','lonavala':'ghats','khandala':'ghats','ghat':'ghats',
      'trek':'ghats'
    };
    for (const k in alias){
      if (q.includes(k)){
        const hit = list.find(a => a.key === alias[k]);
        if (hit) return hit;
      }
    }
    for (const a of list){
      if (q.includes((a.name || '').toLowerCase().split('—')[0].trim().toLowerCase())) return a;
    }
    return null;
  }

  /* ---- answer builders ---- */
  function missAnswer(miss){
    const want = miss.wanted;
    const ref = today();
    const label = want.toLocaleDateString(undefined,
                    { weekday:'long', day:'numeric', month:'long' });
    if (want < ref){
      return `${label} is in the past — I only carry the forward forecast `
           + `(${windowText()}). The Track record section `
           + `has recent rainfall.`;
    }
    return `I don't have ${label}. This forecast covers ${windowText()} — `
         + `seven days, no further. Beyond that the honest answer is that `
         + `nobody can say much specific.`;
  }

  function staleNote(){
    // The page is a static build; if it is not from today, say so before
    // answering a question about "today".
    const ds = dated();
    if (!ds.length) return '';
    const first = ds[0].date;
    const gap = Math.round((today() - first) / 864e5);
    if (gap <= 0) return '';
    return `\n\n_Heads up: this page was built ${gap} day${gap > 1 ? 's' : ''} `
         + `ago (data from ${issued() || 'an earlier run'}). Refresh it for a `
         + `current read._`;
  }

  function dayAnswer(d, q){
    if (d && d._miss) return missAnswer(d);
    q = q || d.day || '';
    const head = (d.headline || '').replace(/\.$/, '');
    let s = `${opener(q, moodOf(d))} **${d.day}**: ${head.toLowerCase()}.`;
    if (d.detail) s += `\n\n${d.detail}`;
    const drv = driverFor(d);
    if (drv) s += `\n\n${drv}`;
    if (d.advice) s += `\n\n${d.advice}`;
    if (d.confidence) s += `\n\n_${d.confidence}_`;
    return s + staleNote();
  }

  /* The kind of rain for a plain-week entry, when the page holds it. */
  function driverFor(d){
    const date = parseLabel(d.day);
    const first = dated()[0];
    const S = pick('rainSource');
    if (date && first && sameDay(date, first.date) && S && S.headline)
      return `What kind of rain: ${S.headline.charAt(0).toLowerCase() + S.headline.slice(1)}.`;
    const rt = pick('rainTypes') || [];
    const hit = date && rt.find(r => {
      const m = (r.day || '').match(/(\d{1,2})\s+([A-Za-z]{3})/);
      return m && +m[1] === date.getDate()
        && MONTHS[date.getMonth()].startsWith(m[2].toLowerCase());
    });
    if (!hit || !d.facts || d.facts.band === 'No / trace rain') return '';
    return `What kind of rain: ${hit.label.toLowerCase()}`
         + (hit.thunder && hit.thunder !== 'none' ? `, thunderstorms ${hit.thunder}` : '') + '.';
  }

  function isWeekendDay(p){
    // Prefer the flag, but fall back to the day name so this still works on a
    // page rendered before the flag existed.
    if (typeof p.isWeekend === 'boolean') return p.isWeekend;
    return /saturday|sunday/i.test(p.day || '');
  }

  function weekendAnswer(){
    const wk = week().filter(isWeekendDay);
    const meta = weekendMeta();
    if (!wk.length){
      return "The weekend isn't inside the current seven-day window. Ask me "
           + "again closer to the time.";
    }
    let s = meta ? `**${meta.verdict}** ${meta.plans}\n\n` : '';
    s += wk.map(d => {
      const head = (d.headline || '').replace(/\.$/, '');
      let t = `**${d.day}** — ${head.toLowerCase()}.`;
      if (d.detail) t += `\n${d.detail}`;
      if (d.advice) t += `\n${d.advice}`;
      return t;
    }).join('\n\n');
    return s;
  }

  function areaAnswer(a){
    let s = `**${a.name}** — ${a.accumulation || (a.weekMm ? '~' + a.weekMm.toFixed(0) + ' mm' : '')} this week.`;
    if (a.plain) s += `\n${a.plain}`;
    if (a.wettestDay) s += `\nWettest day: ${a.wettestDay}.`;
    if (a.character) s += `\n\n${a.character}`;
    return s;
  }

  function alertAnswer(){
    const list = alerts();
    if (!list.length){
      return "Nothing flagged this week, happily — the pattern just holds "
           + "steady the whole way through. Worth saying that's my own read "
           + "rather than an IMD warning, so check them for anything official.";
    }
    const lead = list.length === 1
      ? "One thing worth knowing about:"
      : `${list.length} things worth knowing about:`;
    return lead + "\n\n"
         + list.map(a => `${a.icon} **${a.title}**\n${a.body}`).join('\n\n');
  }

  /* Cold is its own question. heatAnswer used to answer "is it getting
     cold?" in November with the WARMEST day of the week. */
  function coldestLine(){
    const c = pick('coldest');
    if (!c || !c.top || !c.top.length) return '';
    let s = 'Coldest on the list this week: '
      + c.top.map((r, i) => `**${i + 1}. ${r.place}** ${r.tmin.toFixed(1)}°C (${r.day})`).join(', ') + '.';
    if (c.level && c.level.length)
      s += ` ${c.level.map(r => r.place).join(' and ')} ${c.level.length === 1 ? 'is' : 'are'} level with #${c.top.length}.`;
    if (c.lowland)
      s += `\n\nIn the lowland belt it's **${c.lowland.place}**, ${c.lowland.tmin.toFixed(1)}°C on the ${c.lowland.day} — the top three are altitude, this is the cold most people wake up in.`;
    return s;
  }

  function coldAnswer(q){
    // "Where is it coldest?" wants the ranking first, not Kalyan's night.
    if (q && /where|which (place|area|town|city)|coldest place|top ?(3|three)|hill station|ghat/.test(q)){
      const line = coldestLine();
      if (line) return line;
    }
    const t = thermal();
    if (!t || !t.days || !t.days.length) return coldestLine() || heatAnswer();
    const ok = t.days.filter(d => d.tmin != null);
    if (!ok.length) return heatAnswer();
    const c = ok.reduce((a, b) => b.tmin < a.tmin ? b : a);
    let s = `Coldest night: **${c.day}**, down to **${c.tmin.toFixed(1)}°C**`;
    if (c.depMin != null)
      s += ` — ${Math.abs(c.depMin).toFixed(1)}° ${c.depMin < 0 ? 'below' : 'above'} the normal for the date`;
    s += '.';
    const d = c.depMin;
    if (d != null && d <= -4.5 && c.tmin <= 15)
      s += "\n\nBoth halves of IMD's cold-wave test are met that night — "
         + "but it needs two nights in a row before anything is declared, and "
         + "on this coast it almost never is.";
    else if (d != null && d <= -3.5)
      s += `\n\nThat's cold for the date but not a cold wave: IMD wants `
         + `4.5° below normal AND 15°C or lower on this coast. `
         + (d > -4.5 ? `It's ${(d + 4.5).toFixed(1)}° short on the first, ` : `The first is met, `)
         + (c.tmin > 15 ? `${(c.tmin - 15).toFixed(1)}° short on the second.` : `and the second too.`);
    s += "\n\nThe coldest hour is just before sunrise. Kalyan's valley floor "
       + "runs colder than a 25 km model cell can show — cold air pools there "
       + "on still, clear nights.";
    const line = coldestLine();
    if (line) s += '\n\n' + line;
    return s;
  }

  function aqiAnswer(){
    const A = pick('aqi');
    if (!A || !A.length) return "This view doesn't carry the air-quality read — it's on the Kalyan daily page.";
    const today = A[0];
    const worst = A.reduce((a, b) => (b.pmIndex || 0) > (a.pmIndex || 0) ? b : a);
    let s = today.sentence || '';
    if (worst !== today && worst.pmIndex != null)
      s += `\n\nWorst this week: **${worst.day}**, particulate index ${worst.pmIndex} (${(worst.pmCategory || '').toLowerCase()}).`;
    s += "\n\nThis is a model reading on India's CPCB scale. It can't see a "
       + "junction or a building site and tends to run low over Indian cities "
       + "— for the official number, check SAFAR-Mumbai or the nearest CPCB "
       + "station. The shape is the useful part: cleanest around midday, "
       + "worst late evening.";
    return s;
  }

  function cycloneAnswer(){
    const B = pick('basins') || [];
    if (!B.length) return systemAnswer();
    // The headline already opens with the basin's name; drop it so the
    // answer does not read "Arabian Sea — developing. Arabian Sea — ...".
    let s = B.map(b => {
      const head = (b.headline || '').split('**').join('')
        .replace(b.basin + ' — ', '');
      return `**${b.basin}** (${b.status}): ${head}`
        + (b.closestKm != null ? ` Closest approach about ${b.closestKm.toLocaleString()} km.` : '');
    }).join('\n\n');
    s += "\n\nI label strength conservatively from the model's wind ring, and "
       + "a coarse model can't resolve a cyclone's core. Naming a cyclone and "
       + "issuing its warnings is IMD's job, not mine — follow their bulletins "
       + "for anything that's actually heading for land.";
    return s;
  }

  function heatAnswer(){
    const t = thermal(), rows = thermalRows();
    if (!t && !rows.length) return "I don't have the heat/cold outlook on this page.";
    let s = t ? `**${t.headline}.**` : '';
    if (rows.length){
      s += '\n\n' + rows.map(r =>
        `${r.place}: warmest ${r.warmest == null ? '--' : r.warmest.toFixed(0) + '°C'}`
        + (r.peakFeels != null ? `, feels like up to ${r.peakFeels.toFixed(0)}°C` : '')
      ).join('\n');
    } else if (t && t.days && t.days.length){
      const hot = t.days.reduce((a,b) => (b.tmax||-99) > (a.tmax||-99) ? b : a);
      const feel = t.days.reduce((a,b) => (b.heatIndex||-99) > (a.heatIndex||-99) ? b : a);
      s += `\n\nWarmest ${hot.day} at ${hot.tmax.toFixed(0)}°C.`;
      if (feel.heatIndex != null)
        s += ` Peak feels-like ${feel.heatIndex.toFixed(0)}°C on ${feel.day}.`;
    }
    if (t && t.caveat) s += `\n\n_${t.caveat}_`;
    return s;
  }

  function systemAnswer(){
    const sy = systems();
    if (!sy) return "I don't have the systems analysis on this page.";
    let s = sy.trough ? sy.trough + '\n\n' : '';
    if (sy.list && sy.list.length){
      s += sy.list.map(x => `**${x.headline}**\n${x.reasoning}`).join('\n\n');
    } else {
      s += "No significant low pressure area or depression tracked within "
         + "range this week.";
    }
    if (sy.cycloneWindow){
      s += "\n\nThis month sits in an Arabian Sea cyclone window. For anything "
         + "beyond casual tracking, IMD's cyclone bulletins are the authority — "
         + "not me.";
    }
    return s;
  }

  function whyAnswer(){
    const regime = pick('regime'), mech = pick('mechanism');
    // The driver first, in plain words; the regime name is the technical
    // label for the same thing and reads as jargon on its own.
    const S = pick('rainSource');
    const lead = (S && S.headline) ? `**${S.headline}.** ${S.detail}\n\n` : '';
    if (regime || mech){
      let s = lead + (regime ? `In the forecaster's terms it's a **${regime.toLowerCase()}** day` : '');
      const note = pick('regimeNote');
      if (note) s += ` — ${note}`;
      if (mech) s += `\n\n${mech}`;
      return s;
    }
    if (lead) return lead.trim();
    const wr = pick('weekRegime');
    if (wr) return `**${wr.label}.** ${wr.note}`;
    return "I don't have the mechanism breakdown loaded.";
  }

  function nowAnswer(){
    const nc = nowcast();
    if (!nc || !nc.verdict)
      return "No short-range read on this page. The radar links under Rain and radar are the "
           + "better call for the next couple of hours anyway.";
    return `${nc.verdict}\n\nFor the next 0–3 hours radar beats every model `
         + `here — the IMD radar images are under Rain and radar on this page.`;
  }

  function compareAnswer(){
    const list = areas();
    if (list.length < 2){
      return "I don't have enough areas on this page to compare. The **MMR "
           + "week** page has the full nine-area breakdown.";
    }
    const w = list[0], d = list[list.length - 1];
    let s = `Wettest: **${w.name}** (${w.accumulation || w.weekMm.toFixed(0)+' mm'}).\n`
          + `Driest: **${d.name}** (${d.accumulation || d.weekMm.toFixed(0)+' mm'}).\n\n`
          + `Rain isn't uniform across the MMR — coast, transition belt and `
          + `Ghats behave differently in the same setup.`;
    // Never present a ranking from an incomplete field as the final word.
    const total = pick('areasTotal') || 9;
    if (list.length < total){
      s += `\n\n_Note: I have ${list.length} of ${total} areas loaded here. `
         + `The MMR week view carries the full ranking._`;
    }
    return s;
  }


  /* ---- everyday words -------------------------------------------------
     Readers here write the way they talk - "aaj paus padel ka?", "kal
     baarish hogi?". The common Marathi and Hindi words are mapped onto the
     English the routes below understand instead of failing them. "kal" is
     both yesterday and tomorrow; asked of a forecast, it means tomorrow. */
  const LOCAL_WORDS = [
    [/\baaj\b/g, 'today'], [/\bparso\b|\bparva\b/g, 'day after tomorrow'],
    [/\bkal\b|\budya\b/g, 'tomorrow'],
    [/\bpaa?us\b|\bbaa?rish\b|\bbarsaat\b|\bpani\b/g, 'rain'],
    [/\bgarmi\b|\bukad[ae]?\b/g, 'heat'], [/\bthand[ia]?\b/g, 'cold'],
    [/\btoofan\b|\btufan\b|\bvadal\b/g, 'storm'],
    [/\bbijli\b|\bvij\b/g, 'lightning'], [/\bhawa\b|\bvara\b/g, 'wind'],
  ];
  function localise(q){
    let t = q;
    for (const [re, w] of LOCAL_WORDS) t = t.replace(re, w);
    return t;
  }

  /* ---- Sam's notes (samkb.py) ----------------------------------------- */
  const KB = (typeof SAM_KB !== 'undefined' && Array.isArray(SAM_KB) ? SAM_KB : [])
    .map(e => Object.assign({}, e, { re: e.keys.map(k => new RegExp(k, 'i')) }));
  function kbMatch(q){
    let best = null, n = 0;
    for (const e of KB){
      const hits = e.re.filter(r => r.test(q)).length;
      if (hits > n){ best = e; n = hits; }
    }
    return best;
  }
  function kbById(id){ return KB.find(e => e.id === id) || null; }
  // Asking what something IS, rather than what the weather will do.
  const CONCEPT = /^(what|why|how|explain|define|meaning|tell me about|what's|whats|is it true|difference)\b|\bmean(s|ing)?\b|\bdifference\b|\bexplain\b|\bhow (does|do|is|are)\b|\bwhat (is|are|does)\b|\b(the same|same (low|system|one)|different (lows?|systems?))\b/;
  const EXPLICIT_DATE = /\b(today|tonight|tomorrow|tmrw|yesterday|monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend|\d{1,2}\s*(st|nd|rd|th)|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)\b/;

  /* ---- conversation memory ---------------------------------------------
     Enough to follow "and tomorrow?", "why?" and "tell me more" the way a
     person would, without pretending to remember more than the last turn. */
  const ctx = { route: null, kb: null };

  const BAND = v => v < 0.5 ? 'nothing' : v < 2.5 ? 'light rain'
                  : v < 7.5 ? 'moderate rain' : v < 20 ? 'heavy rain'
                  : 'very heavy rain';

  /* ---- live radar ------------------------------------------------------ */
  function radarNow(){ return pick('radarNow'); }
  const BELT_ALIAS = [
    [/kalyan|dombivli|thane|bhiwandi|ulhasnagar|titwala/, 'Kalyan'],
    [/badlapur|ambernath|karjat|neral|shelu/, 'Badlapur'],
    [/navi mumbai|vashi|panvel|kharghar|nerul|belapur|airoli/, 'Navi Mumbai'],
    [/malad|borivali|andheri|goregaon|kandivali|dahisar|jogeshwari|western suburb/, 'Malad'],
    [/dadar|colaba|island city|south mumbai|churchgate|worli|byculla|parel/, 'Dadar'],
    [/vasai|virar|palghar|nalasopara|bhayandar|mira road/, 'Vasai'],
    [/igatpuri|kasara/, 'Igatpuri'],
    [/matheran|lonavala|khandala|khopoli/, 'Matheran'],
    [/malshej|murbad|junnar/, 'Malshej'],
  ];
  function findBelt(q, belts){
    for (const [re, key] of BELT_ALIAS){
      if (re.test(q)){
        const b = belts.find(x => (x.name || '').includes(key));
        if (b) return b;
      }
    }
    return null;
  }
  function beltLine(b){
    const here = b.hereMmH >= 0.5
      ? `**${BAND(b.hereMmH)}** overhead (about ${Math.max(1, Math.round(b.hereMmH))} mm/hr)`
      : 'nothing overhead';
    const near = (b.nearMmH >= 2.5 && b.nearKm > 3)
      ? `, with ${BAND(b.nearMmH)} about ${b.nearKm} km away` : '';
    const doubt = b.doubt === 'clutter'
      ? ' — unconfirmed: the other radar sees nothing there, so it may be clutter off the hills'
      : b.doubt === 'blocked'
      ? ' — the other radar has rain there that this one may be missing' : '';
    return `${here}${near}${doubt}`;
  }
  /* Minutes between the scan and the reader's clock, not the build's. */
  function scanAgeNow(){
    const R = radarNow();
    const m = (issued() || '').match(/(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})/);
    if (!R || !R.at || !m) return null;
    const mon = MONTHS.findIndex(x => x.startsWith(m[2].toLowerCase()));
    const hm = R.at.split(':').map(Number);
    if (mon < 0 || hm.length < 2) return null;
    const t = new Date(+m[3], mon, +m[1], hm[0], hm[1]);
    return Math.round((Date.now() - t.getTime()) / 60000);
  }
  function fmtAge(min){
    if (min < 90) return `${min} minutes`;
    if (min < 36 * 60) return `${Math.round(min / 60)} hours`;
    return `${Math.round(min / 1440)} days`;
  }
  function radarAnswer(q){
    const R = radarNow();
    if (!R || !R.belts || !R.belts.length) return nowAnswer();
    const name = (R.site || 'radar').replace(/ DWR Mumbai.*$/, '').trim();
    const age = scanAgeNow();
    let s = '';
    if (age != null && age > 60){
      s += `One thing first — the newest radar on this page is from ${R.at}, `
         + `about ${fmtAge(age)} ago, so it's history rather than now. IMD's `
         + `live radar (linked on the page) is the thing to open.\n\n`;
    }
    const belt = findBelt(q, R.belts);
    if (belt){
      const mood = belt.doubt === 'clutter' ? 'unsure'
                 : belt.hereMmH >= 7.5 ? 'bad' : belt.hereMmH < 0.5 ? 'good' : 'neutral';
      s += `${opener(q, mood)} on the ${name} radar (${R.when}), `
         + `${belt.name.replace(/ belt$/, '')} has ${beltLine(belt)}.`;
    } else {
      const wet = R.belts.filter(b => b.hereMmH >= 0.5 && b.doubt !== 'clutter');
      s += wet.length
        ? `On the ${name} radar (${R.when}), rain is falling over `
          + wet.map(b => b.name.replace(/ belt$/, '')).join(', ') + '.'
        : `On the ${name} radar (${R.when}), nothing is reaching the ground anywhere in the MMR.`;
      const home = R.belts.find(b => /Kalyan/.test(b.name || ''));
      if (home) s += `\n\nOver Kalyan: ${beltLine(home)}.`;
      const heavy = R.belts.filter(b => b.nearMmH >= 7.5 && b.nearKm > 3 && b !== home);
      if (heavy.length){
        s += `\n\nHeavier cells nearby: ` + heavy.slice(0, 3).map(b =>
          `${BAND(b.nearMmH)} ~${b.nearKm} km from ${b.name.replace(/ belt$/, '')}`).join('; ') + '.';
      }
    }
    if (R.note) s += `\n\n_${R.note}_`;
    if (R.checkNote) s += `\n\n_${R.checkNote}_`;
    return s + `\n\nRadar is right about where and whether far more than exactly how much.`;
  }

  /* ---- what kind of rain ---------------------------------------------- */
  function parseShort(label){
    // "Tue 22 Sep" - the weekly labels use short month names.
    const m = (label || '').match(/(\d{1,2})\s+([A-Za-z]{3})/);
    if (!m) return null;
    const mon = MONTHS.findIndex(x => x.startsWith(m[2].toLowerCase()));
    if (mon < 0) return null;
    const y = ((issued() || '').match(/(\d{4})/) || [0, new Date().getFullYear()])[1];
    return new Date(+y, mon, +m[1]);
  }
  function thunderWords(t){
    return t === 'likely' ? 'thunderstorms likely'
         : t === 'possible' ? 'thunderstorms possible' : '';
  }
  function rainTypeAnswer(q){
    const S = pick('rainSource');
    const rt = pick('rainTypes') || [];
    const want = targetDate(q);
    const first = dated()[0];
    const isFirst = !want || (first && sameDay(want, first.date));
    if (isFirst && S && S.headline){
      let s = `**${S.headline}.** ${S.detail}`;
      const tw = thunderWords(S.thunder);
      if (tw) s += `\n\n**${tw[0].toUpperCase() + tw.slice(1)}.**`;
      if (S.terrain) s += `\n\n${S.terrain}`;
      return s;
    }
    if (want && rt.length){
      const hit = rt.find(r => { const d = parseShort(r.day); return d && sameDay(d, want); });
      if (hit){
        const tw = thunderWords(hit.thunder);
        return `**${hit.day}: ${hit.label}.** ${hit.headline}.` + (tw ? ` ${tw[0].toUpperCase() + tw.slice(1)}.` : '');
      }
    }
    if (rt.length){
      return "Here's what drives the rain, day by day:\n\n"
        + rt.map(r => `**${r.day}** — ${r.label}` + (thunderWords(r.thunder) ? ` (${thunderWords(r.thunder)})` : '')).join('\n')
        + "\n\nA change of driver matters more than a change of total — monsoon rain and easterly storms land on opposite sides of the Ghats.";
    }
    if (S && S.headline) return `Today: **${S.headline}.** ${S.detail}\n\n_I only hold today's rain type on this page; the MMR week view has every day._`;
    const k = kbById('rain_types');
    return k ? k.a : "I don't have the rain-type read on this page.";
  }

  /* ---- timing, accuracy, models, regions, background ------------------- */
  function arrivalsAnswer(q){
    const A = pick('arrivals');
    if (!A || !A.available || !A.list) return nowAnswer();
    const R = radarNow();
    const hit = findBelt(q, A.list) || A.list.find(x => /Kalyan/.test(x.name || ''));
    let s = `Rain areas are drifting from about ${Math.round(A.fromDeg)}° at roughly `
          + `${A.speedKmh} km/h (the three models ${A.agreement === 'tight' ? 'agree closely' : 'differ a bit'} on that).`;
    if (hit) s += `\n\n**${hit.name}**: ${hit.sentence}`;
    const soon = A.list.filter(x => x !== hit && (x.now || (x.eta && x.eta > 0)));
    if (soon.length) s += `\n\nElsewhere: ` + soon.slice(0, 4).map(x =>
      `${x.name.replace(/ belt$/, '')} ${x.now ? 'now' : 'in ~' + x.eta + ' h'}`).join(', ') + '.';
    s += `\n\nThat's distance divided by the steering wind, so it assumes the rain keeps going — cells grow and die on the way.`;
    if (R) s += ` For what's falling right now, ask me about the radar.`;
    return s;
  }
  function trackAnswer(){
    const T = pick('track');
    const k = kbById('accuracy');
    if (!T || !T.available) return k ? k.a : "No scorecard on this page.";
    return T.summary + (k ? `\n\n${k.a}` : '');
  }
  function modelsAnswer(){
    const M = pick('models') || [];
    if (!M.length){ const k = kbById('no_average'); return k ? k.a : "No model breakdown on this page."; }
    let s = `For today at Kalyan West: ` + M.map(m => `${m.name} ${m.mm} mm (${m.band.toLowerCase()})`).join(', ') + '.';
    const sw = pick('spreadWarning');
    if (sw) s += `\n\n${sw}`;
    s += `\n\nI never average them — when they disagree it usually means the outcome hinges on something small, like exactly where a storm fires. Trust what they agree on more than what they don't.`;
    return s;
  }
  function confidenceAnswer(){
    const c = pick('confidence');
    if (!c) { const k = kbById('confidence'); return k ? k.a : "No confidence breakdown on this page."; }
    return `Today: **${c.occurrence}** confidence it rains, **${c.amount}** on how much, **${c.timing}** on when.\n\n${c.rationale || ''}`;
  }
  function regionHit(q){
    const R = pick('regions');
    if (!R || !R.list) return null;
    const words = q.split(/[^a-z]+/).filter(w => w.length >= 4);
    return R.list.find(r => words.some(w => (r.name || '').toLowerCase().includes(w))) || null;
  }
  function regionAnswer(r){
    const R = pick('regions');
    let s = `**${r.name}**: ${r.wet ? `${r.band.toLowerCase()}, about ${Math.round(r.totalMm)} mm over the week` : 'mostly dry this week'}`;
    if (r.wet && r.peakDay) s += `, wettest on ${r.peakDay} (${r.peakLo}–${r.peakHi} mm)`;
    s += '.';
    if (r.perModel) s += ` Models for that day: ` + Object.entries(r.perModel).map(([k, v]) => `${k} ${v}`).join(', ') + ' mm.';
    if (r.note) s += `\n\n${r.note}`;
    if (R && R.lead && R.lead.headline) s += `\n\nThe system driving it: ${R.lead.headline}.`;
    return s;
  }
  function driversAnswer(){
    const Dv = pick('drivers');
    const k = kbById('climate_drivers');
    if (!Dv) return k ? k.a : "The climate drivers are on the MMR week view.";
    // First two real sentences; skip lead-ins like "Here is why."
    const first = t => ((t || '').match(/[^.]+(\.|$)/g) || [])
      .filter(x => x.trim().length > 24).slice(0, 2).join('').trim();
    const parts = [];
    for (const key of ['enso', 'iod', 'mjo', 'miso']){
      const x = Dv[key];
      if (x && x.text) parts.push(`**${key.toUpperCase()}**: ${first(x.text)}`);
    }
    return (parts.length ? parts.join('\n\n') : (k ? k.a : ''))
         + "\n\nThey tilt the odds over weeks, not any single day.";
  }
  function upstreamAnswer(){
    const U = pick('upstream');
    const k = kbById('upstream');
    if (!U || !U.available) return k ? k.a : "No upstream read on this page.";
    return (U.reading || `The moisture-carrying jet is ${U.jet}: ${U.jetNote}. Mid-levels: ${U.dryNote}.`)
         + (k ? `\n\n${k.a}` : '');
  }
  /* ---- the elements added after rain ---- */
  function monsoonAnswer(){
    const M = pick('monsoonState');
    if (!M) return "This view doesn't carry the monsoon-state read — it's on "
                 + "the Kalyan daily page.";
    let s = `**${M.label}.** ${M.sentence}`;
    const met = (M.criteria || []).filter(c => c.ok);
    const not = (M.criteria || []).filter(c => !c.ok);
    if (met.length) s += `\n\nMet: ` + met.map(c => c.name.toLowerCase()).join('; ') + '.';
    if (not.length) s += `\nNot met: ` + not.map(c => c.name.toLowerCase()).join('; ') + '.';
    s += "\n\nIMD declares withdrawal from its own station network — this is "
       + "me reading the same criteria off the model analysis, so treat it as "
       + "the signature arriving rather than the date being set.";
    return s;
  }
  function fogAnswer(q){
    const F = pick('fog');
    // Honour a named day. Answering "will it be foggy tomorrow?" with
    // Monday's fog is true and still reads as yes.
    const want = q ? targetDate(q) : null;
    if (want && F && F.length){
      const label = `${['Sun','Mon','Tue','Wed','Thu','Fri','Sat'][want.getDay()]} `
                  + String(want.getDate()).padStart(2, '0');
      const onDay = F.find(x => (x.day || '').startsWith(label));
      if (!onDay)
        return `No fog or mist expected that morning. The next one I can see `
             + `is **${F[0].day}** — ${F[0].sentence}`;
      return `**${onDay.day}** — ${onDay.sentence}`;
    }
    if (!F || !F.length)
      return "No fog or mist in the next seven mornings. I look for four "
           + "things together: the air cooling to within a degree or two of "
           + "its dew point, wind under about 3 m/s, a clear sky, and a big "
           + "overnight temperature fall — that last one is what separates "
           + "real radiation fog from air that is merely damp.";
    const f = F[0];
    let s = `**${f.day}** — ${f.sentence}`;
    if (F.length > 1) s += `\n\n${F.length} mornings flagged this week.`;
    s += "\n\nOnly GFS publishes a visibility field for this point, so I work "
       + "from the ingredients and show you each model separately rather than "
       + "averaging a disagreement into false confidence.";
    return s;
  }
  function windAnswer(){
    const W = pick('wind');
    if (!W || !W.length) return "No wind read on this view.";
    const w = W[0];
    let s = `**${w.day}** — ${w.sentence}`;
    const gusty = W.filter(x => x.gustKmph && x.gustKmph >= 35);
    if (gusty.length){
      const top = gusty.reduce((a, b) => b.gustKmph > a.gustKmph ? b : a);
      s += `\n\nWindiest: **${top.day}**, gusting ${top.gustKmph} kmph. `
         + `IMD's fishermen's advisory starts at 35 kmph and "squally" at 45.`;
    } else {
      s += `\n\nNothing above IMD's 35 kmph advisory threshold this week.`;
    }
    const sb = W.filter(x => x.seaBreezeHour !== null && x.seaBreezeHour !== undefined);
    if (sb.length)
      s += `\n\nThe sea breeze reaches Kalyan around ${sb[0].seaBreezeHour}:00 `
         + `on ${sb[0].day} — it arrives later here than on the shore because `
         + `the front has 30-odd km of land to cross first.`;
    return s;
  }
  function feelsAnswer(){
    const W = pick('wind');
    if (!W || !W.length) return heatAnswer();
    const withFeel = W.filter(x => x.feels !== null && x.feels !== undefined);
    if (!withFeel.length) return heatAnswer();
    const top = withFeel.reduce((a, b) => b.feels > a.feels ? b : a);
    let s = `Worst on **${top.day}**: feels like **${top.feels}°C** against a `
          + `real ${top.temp}°C`
          + (top.gap ? ` — the humidity alone is adding ${top.gap}°C` : '') + '.';
    if (top.band) s += `\n\n${top.band} on IMD's heat-index scale: ${top.bandNote}`;
    s += "\n\nThis is the NWS heat index — temperature and humidity only. It "
       + "is a shade figure: standing in the sun is worse than this, and a "
       + "breeze takes some back, which is why I report the wind separately "
       + "instead of hiding it inside one number.";
    const rest = withFeel.filter(x => x !== top && x.feels >= 40);
    if (rest.length) s += `\n\n${rest.length + 1} days this week reach 40°C or more.`;
    return s;
  }

  function tideAnswer(){
    const k = kbById('tide');
    const url = pick('tideUrl');
    return (k ? k.a : '') + (url ? `\n\nIMD tide table: ${url}` : '');
  }
  function moreAnswer(){
    switch (ctx.route){
      case 'day':   return whyAnswer();
      case 'radar': {
        const R = radarNow();
        if (!R || !R.belts) return helpAnswer();
        return `Every area on the last scan (${R.when}):\n\n`
          + R.belts.map(b => `**${b.name.replace(/ belt$/, '')}** — ${beltLine(b)}`).join('\n');
      }
      case 'type':  { const k = kbById('rain_types'); return k ? k.a : helpAnswer(); }
      case 'alerts': return systemAnswer();
      case 'kb':    {
        const k = kbById(ctx.kb);
        return k ? `That's the heart of it. If it helps, ask me how it plays out today — "what kind of rain is it today?" or "is it raining now?"` : helpAnswer();
      }
      default:      return alertAnswer();
    }
  }

  function helpAnswer(){
    return "Ask me the way you'd ask a friend who follows the weather — in "
         + "English, Hindi or Marathi. For example:\n"
         + "• is it raining in Thane right now\n"
         + "• will it rain tomorrow / on Sunday / this weekend\n"
         + "• what kind of rain is it — monsoon, storms, a low?\n"
         + "• when will the rain reach Kalyan\n"
         + "• anything to watch out for\n"
         + "• what's clutter / what does dBZ mean / why is Pune drier\n"
         + "• how accurate have you been";
  }

  /* ---- routing ---- */
  function route(raw){
    const q = localise((raw || '').toLowerCase().trim());
    if (!q) return helpAnswer();

    if (/^(hi|hello|hey|namaste|namaskar|yo|good (morning|afternoon|evening))\b/.test(q))
      return "Hello! Ask me anything about the weather here — right now, "
           + "later today, or the week ahead.";

    if (/^(thank|thanks|thx|cheers|great|nice|ok|okay|cool)\b/.test(q))
      return "Any time. Shout if you want a particular day or suburb checked.";

    if (/^(why|how come|but why)\??$/.test(q)){ ctx.route = 'why'; return whyAnswer(); }
    if (/^(more|tell me more|details?|go on|and\??|explain( more)?|elaborate)\??$/.test(q))
      return moreAnswer();
    if (/\bhelp\b|what can (you|i)|how do i use/.test(q)) return helpAnswer();

    // Asking what something IS -> Sam's notes, unless it's clearly about a day.
    const kb = kbMatch(q);
    if (kb && CONCEPT.test(q) && !EXPLICIT_DATE.test(q) && !/\b(now|currently)\b/.test(q)){
      ctx.route = 'kb'; ctx.kb = kb.id; return kb.a;
    }
    // Practical questions about a day ("safe to trek on Thursday?"): the
    // advice, then that day's actual forecast, rather than advice alone.
    if (kb && /\bsafe|safety|dangerous|\btrek|\bhike|\bpicnic|\bfort\b|waterfall/.test(q)){
      ctx.route = 'kb'; ctx.kb = kb.id;
      const d = findDay(q);
      if (d && !d._miss){
        const drv = driverFor(d);
        return `${kb.a}\n\n**For ${d.day}:** ${(d.headline || '').replace(/\.$/, '').toLowerCase()}.`
             + (d.detail ? ` ${d.detail}` : '') + (drv ? ` ${drv}` : '');
      }
      return kb.a;
    }

    // What is falling now - the radar, never the model.
    if (/\bis it (raining|pouring|drizzling)\b|\braining (now|here|right now|at the moment)\b|\b(right now|currently|at the moment|abhi)\b|\bradar\b|\bnow\b.*\brain|\brain\b.*\bnow\b/.test(q)){
      ctx.route = 'radar'; return radarAnswer(q);
    }
    if (/(kind|type|sort) of rain|what.*(driv|caus)|\bthunder|\blightning|\bstorm|easterl|northerl|westerl|monsoon (wind|flow)|withdraw|pulling back/.test(q)){
      ctx.route = 'type'; return rainTypeAnswer(q);
    }
    /* Elements added after the rain engine. These sit ABOVE the
       arrival and heat/alert routes, because "when does the sea breeze arrive"
       matched the rain-ETA route on the word "arrive" and answered with where
       the rain bands were. The specific question has to be asked first. */
    if (/\baqi\b|air quality|pollut|smog|pm ?2\.?5|pm ?10|breath|pradushan/.test(q)){
      ctx.route = 'aqi'; return aqiAnswer();
    }
    if (/cyclon|depression|bay of bengal|arabian sea|landfall|toofan|tufan|chakrivadal/.test(q)){
      ctx.route = 'cyclone'; return cycloneAnswer();
    }
    if (/\bcold|chill|thand|winter|sweater|jacket|minimum temp|coldest|night.*(cold|cool)/.test(q)){
      ctx.route = 'cold'; return coldAnswer(q);
    }
    if (/\bfog|mist|haze|visibilit|dhund/.test(q)){
      ctx.route = 'fog'; return fogAnswer(q);
    }
    if (/\bwind|breez|gust|squall|windy|hawa|storm.*wind|sea ?breeze/.test(q)){
      ctx.route = 'wind'; return windAnswer();
    }
    if (/feels? like|apparent|humidex|heat index|real feel|muggy|sticky|oppressiv/.test(q)){
      ctx.route = 'feels'; return feelsAnswer();
    }
    if (/monsoon.*(over|end|gone|left|withdraw|retreat|finish)|withdraw|retreat|(is|has) the monsoon|season (over|chang)/.test(q)){
      ctx.route = 'monsoon'; return monsoonAnswer();
    }

    if (/when will (it|the rain)|\breach\b|\barriv|how long (until|till|before)|coming (towards|to|here)|\beta\b/.test(q)){
      ctx.route = 'arrive'; return arrivalsAnswer(q);
    }
    if (/accura|track record|how good (are|is|were)|hit rate|scorecard|how reliable|(right|wrong) (last|yesterday)/.test(q)){
      ctx.route = 'track'; return trackAnswer();
    }
    if (/confiden|how sure|how certain/.test(q)){ ctx.route = 'conf'; return confidenceAnswer(); }
    if (/\b(ecmwf|gfs|icon)\b|\bmodels?\b/.test(q)){ ctx.route = 'models'; return modelsAnswer(); }
    if (/el ni|la ni|\benso\b|\biod\b|dipole|\bmjo\b|\bmiso\b/.test(q)){ ctx.route = 'drivers'; return driversAnswer(); }
    if (/somali|\bjet\b|dry air/.test(q)){ ctx.route = 'upstream'; return upstreamAnswer(); }
    if (/\btide|waterlog/.test(q)){ ctx.route = 'tide'; return tideAnswer(); }

    if (/weekend/.test(q)){ ctx.route = 'day'; return weekendAnswer(); }
    if (/warn|alert|danger|risk|flood/.test(q)){ ctx.route = 'alerts'; return alertAnswer(); }
    if (/heat|hot|temperature|cold|cool|humid|feels like/.test(q)){ ctx.route = 'heat'; return heatAnswer(); }
    if (/low pressure|\blpa\b|depression|cyclone|\bsystem|trough/.test(q)){ ctx.route = 'systems'; return systemAnswer(); }
    if (/^why|why is|why are|reason|because|mechanism|cause/.test(q)){ ctx.route = 'why'; return whyAnswer(); }
    if (/next few hours|nowcast|this evening|tonight/.test(q) && !findDay(q)){ ctx.route = 'radar'; return nowAnswer(); }
    if (/wettest|driest|compare|which (place|area|part)|most rain/.test(q)){ ctx.route = 'areas'; return compareAnswer(); }

    // Beyond the MMR: Pune, Nashik, Konkan, Marathwada...
    const region = regionHit(q);
    const area = findArea(q);
    if (region && !area){ ctx.route = 'region'; return regionAnswer(region); }
    // Outside the MMR, with no regional outlook on this view: say so rather
    // than answer for Kalyan as though that were the question.
    if (!region && !area && !pick('regions')
        && /\b(pune|nashik|konkan|ratnagiri|sindhudurg|goa|aurangabad|marathwada|vidarbha|nagpur|satara|kolhapur|solapur|gujarat|karnataka)\b/.test(q)){
      const d0 = week()[0];
      return "That's outside what this page carries — the regional outlook for "
           + "the rest of Maharashtra is on the MMR week view."
           + (d0 ? `\n\nFor Kalyan West today: ${d0.headline}` : '');
    }

    const day = findDay(q);
    if (day && day._miss) return missAnswer(day);
    if (day && area){
      ctx.route = 'day';
      return `${dayAnswer(day, q)}\n\n_That's the Kalyan-anchored day forecast. `
           + `For ${area.name} specifically I only hold the weekly figure: `
           + `${area.accumulation || (area.weekMm ? '~'+area.weekMm.toFixed(0)+' mm' : 'n/a')}, `
           + `wettest ${area.wettestDay || 'n/a'}._`;
    }
    if (day){ ctx.route = 'day'; return dayAnswer(day, q); }
    if (area){ ctx.route = 'areas'; return areaAnswer(area); }

    // A place was clearly meant but no area data is loaded anywhere.
    if (!areas().length && /ghat|lonavala|matheran|thane|vasai|virar|palghar|alibag|panvel|navi|badlapur|karjat|borivali|andheri|bandra|colaba|suburb|dombivli|bhiwandi|pune/.test(q)){
      const d0 = week()[0];
      return "I don't have per-area figures loaded — those come from the "
           + "weekly MMR run.\n\n"
           + (d0 ? `For Kalyan: ${d0.headline}` : '');
    }

    // A concept named without a question word ("clutter?", "rain shadow").
    if (kb){ ctx.route = 'kb'; ctx.kb = kb.id; return kb.a; }

    if (/rain|wet|shower|spell|umbrella/.test(q)){
      const days = week();
      ctx.route = 'day';
      if (days.length) return `Here's the week:\n\n`
        + days.map(d => `**${d.short || d.day}** — ${d.headline}`).join('\n');
    }

    return "I couldn't match that to anything on this page, and I'd rather "
         + "say so than guess. Try asking it another way — or one of these:\n\n"
         + helpAnswer();
  }

  /* Follow-up chips that fit where the conversation is. */
  function suggest(){
    switch (ctx.route){
      case 'day':    return ["Why?", "What kind of rain?", "Is it raining now?", "Tomorrow?"];
      case 'radar':  return ["Tell me more", "When will it reach Kalyan?", "What's clutter?", "Today's forecast?"];
      case 'type':   return ["Thunderstorm safety?", "Why is Pune drier?", "Tomorrow?", "Any warnings?"];
      case 'arrive': return ["Is it raining now?", "How heavy?", "Today's forecast?", "Any warnings?"];
      case 'kb':     return ["Is it raining now?", "What kind of rain today?", "Tomorrow?", "How accurate are you?"];
      case 'alerts': return ["Any low pressure system?", "Weekend?", "Is it raining now?", "What kind of rain?"];
      case 'fog':    return ["How do you spot fog?", "What's the wind doing?", "Tomorrow?", "Is the monsoon over?"];
      case 'wind':   return ["When does the sea breeze arrive?", "What does it feel like?", "Any warnings?", "Tomorrow?"];
      case 'feels':  return ["Why so humid?", "What's the wind doing?", "Any heat warnings?", "Tomorrow?"];
      case 'monsoon':return ["What kind of rain now?", "Will it rain again?", "What's the wind doing?", "Any warnings?"];
      case 'aqi':    return ["Why is winter air worse?", "Is it getting cold?", "Any fog?", "Any warnings?"];
      case 'cold':   return ["Is this a cold wave?", "How's the air?", "Any fog tomorrow?", "Any cyclones?"];
      case 'cyclone':return ["Will it reach Mumbai?", "Is it getting cold?", "How's the air?", "Any warnings?"];
      default:       return ["Is it raining now?", "Today?", "What kind of rain?", "Any warnings?", "How's the weekend?"];
    }
  }

  // Every answer goes through deCite, so no route can leak a citation.
  return { answer: (q) => deCite(route(q)), help: helpAnswer, suggest };
})();

/* ==========================================================================
   Sam with Claude - on the claude.ai page only.

   The published Artifact may ask Claude through the `sample` capability, on
   the VIEWER's own Claude account, with their permission (asked once, on the
   first question). There Sam stops being a set of rules: Claude reads a
   digest of everything on this page plus Sam's notes, and answers whatever
   was asked, in whatever language, following the conversation.

   Everywhere else - GitHub Pages, the local file, a viewer who says no, a
   rate limit - `claude.use` is absent or fails and the rule-based SK above
   answers instead. Nothing depends on this path existing.

   The digest is assembled from NAMED fields, never by dumping the payload:
   the payload also carries a map key and a 140 KB radar picture, and neither
   belongs in a prompt.
   ========================================================================== */
const SamAI = (() => {
  let sample = null;
  let off = false;
  let busy = null;                 // AbortController of the call in flight
  const turns = [];                // the visible chat, oldest first
  const BUDGET = 60000;            // bytes; the platform's cap is 64 KiB

  function start(){
    if (!(window.claude && typeof window.claude.use === 'function')){ off = true; return; }
    window.claude.use('sample').then(s => {
      if (s){ sample = s; skodaMode(true); } else { off = true; }
    }).catch(() => { off = true; });
  }
  const ready = () => !!sample && !off;

  const clean = v => String(v == null ? '' : v)
    .replace(/<[^>]+>/g, ' ').replace(/\*\*/g, '').replace(/\s+/g, ' ').trim();
  const bytes = s => new TextEncoder().encode(s).length;

  function views(){
    const dly = (DAILY && DAILY.page !== 'weekly') ? DAILY : null;
    const wk = WEEKLY || ((DAILY && DAILY.page === 'weekly') ? DAILY : null);
    return [dly || {}, wk || {}];
  }

  /* Sections in priority order; the tail is dropped first if space runs out. */
  function sections(){
    const [d, w] = views();
    const S = [];
    const add = (title, lines) => {
      const body = (Array.isArray(lines) ? lines : [lines]).map(clean).filter(Boolean).join('\n');
      if (body) S.push(`## ${title}\n${body}`);
    };
    add('Page', [
      d.issued ? `Built ${d.issued} for ${d.validDate}. Season: ${d.season}.` : '',
      w.issued ? `MMR week view built ${w.issued}, covering ${w.validDate}.` : '',
      'Home: Kalyan West, in the transition belt between the Mumbai coast and the Western Ghats.',
    ]);
    add('Right now (the page\'s top line)', d.nowLine);
    const R = d.radarNow;
    if (R && R.belts){
      add('Radar - what is falling now (observation)', [
        `${R.site}, ${R.when}${R.ageMin != null ? `, ${R.ageMin} min old when the page was built` : ''}.`,
        R.note, R.checkNote,
        ...R.belts.map(b => `${b.name}: ${b.hereMmH >= 0.5 ? `${b.hereMmH} mm/hr overhead` : 'nothing overhead'}`
          + (b.nearMmH >= 2.5 && b.nearKm > 3 ? `; ${b.nearMmH} mm/hr about ${b.nearKm} km away` : '')
          + (b.secondMmH != null && R.secondName ? `; ${R.secondName} check ${b.secondMmH} mm/hr` : '')
          + (b.doubt ? `; ${b.doubt === 'clutter' ? 'UNCONFIRMED - other radar sees nothing, possibly clutter' : 'other radar has rain here, this beam may be blocked'}` : '')),
        R.peakDbz ? `Strongest return in range: ${Math.round(R.peakDbz)} dBZ (~${R.peakMmH} mm/hr).` : '',
      ]);
    }
    const rs = d.rainSource;
    if (rs && rs.headline) add('What kind of rain today', [
      `${rs.label}: ${rs.headline}. ${rs.detail}`,
      rs.terrain, rs.thunder && rs.thunder !== 'none' ? `Thunderstorms ${rs.thunder}.` : '',
      rs.windFrom != null ? `850 hPa wind from ${rs.windFrom} deg at ${rs.windMs} m/s.` : '',
      (rs.contributors || []).length ? `Also in play: ${rs.contributors.join('; ')}.` : '',
    ]);
    if (d.validDate) {
      const ig = d.ingredients || {}, c = d.confidence || {};
      add(`Today at Kalyan West (${d.validDate})`, [
        `Chance of measurable rain (2.5 mm+): ${d.probability}% from ${d.members} GFS-ensemble members. Models: ${d.rainLo}-${d.rainHi} mm (${d.categoryLo} to ${d.categoryHi}); median ${d.rainMedian} mm.`,
        (d.models || []).map(m => `${m.name} ${m.mm} mm (${m.band})`).join(', '),
        d.spreadWarning,
        `Character: ${d.character} - ${d.characterNote}. About ${d.wetHours} wet hours, peak ${d.peakRate} mm/hr.`,
        (d.windows || []).map(x => `${x.label} ${x.start}-${x.end}h: ${x.mm} mm, peak ${x.peak} mm/hr, risk ${x.risk}`).join('; '),
        `Confidence: ${c.occurrence} on whether it rains, ${c.amount} on amount, ${c.timing} on timing. ${c.rationale || ''}`,
        `Regime: ${d.regime} - ${d.regimeNote} ${d.mechanism}`,
        `Ingredients: dew point ${ig.dewPoint}C; RH 925/850/700 hPa ${ig.rh925}/${ig.rh850}/${ig.rh700}%; precipitable water ${ig.pwat} mm (${ig.depthClass} moisture); 850 hPa wind ${ig.wind850Dir} ${ig.wind850Speed} m/s, terrain lift ${ig.forcingClass}; CAPE peak ${ig.capePeak} J/kg (${ig.capeClass}); shear ${ig.shear} m/s. ${ig.stormMode || ''}`,
        d.gradientVerdict,
      ]);
    }
    const nc = d.nowcast, A = d.arrivals, B = d.belts;
    add('Next few hours (models, not observation)', [
      nc && nc.verdict,
      nc && nc.hours ? nc.hours.map(h => `${h.t} ${h.mm} mm`).join(', ') : '',
      B && B.headline,
      B && B.list ? B.list.map(b => `${b.name}: ${b.sentence}`).join('\n') : '',
      A && A.available ? `Rain areas moving from ${A.fromDeg} deg at ${A.speedKmh} km/h (models ${A.agreement}).` : '',
      A && A.list ? A.list.map(x => `${x.name}: ${x.now ? 'now' : x.eta ? `in ~${x.eta} h` : 'nothing arriving'} - ${x.sentence}`).join('\n') : '',
    ]);
    const al = d.alerts || w.alerts || [];
    add('Major weather shifts (alerts)', al.map(a =>
      `${a.label}: ${a.title}. ${a.body}` + ((a.points || []).length ? ' Possibilities: ' + a.points.join(' | ') : '')));
    add('Day by day (Kalyan West)', (d.plainWeek || []).map(p =>
      `${p.day}: ${p.headline} ${p.detail} ${p.advice} (${p.confidence})`));
    add('Kind of rain, day by day', (w.rainTypes || []).map(r =>
      `${r.day}: ${r.label} - ${r.headline}${r.thunder && r.thunder !== 'none' ? `; thunder ${r.thunder}` : ''}`));
    if (d.weekend) add('Weekend', `${d.weekend.verdict} ${d.weekend.plans}`);
    const ar = (w.areas && w.areas.length ? w.areas : d.areas) || [];
    add('MMR areas this week', ar.map(a =>
      `${a.name}: ${a.accumulation || (a.weekMm != null ? `~${a.weekMm} mm` : '')}, wettest ${a.wettestDay || '-'}. ${a.plain || ''} (${a.character || ''})`));
    const rg = w.regions;
    if (rg && rg.list) add('Maharashtra and beyond (regional outlook)', [
      rg.lead ? `Driven by: ${rg.lead.headline} (min ${rg.lead.pressure} hPa, closest ${rg.lead.closestKm} km).` : '',
      ...rg.list.map(r => `${r.name}: ${r.wet ? `${r.band}, ~${r.totalMm} mm this week, peak ${r.peakDay} (${r.peakLo}-${r.peakHi} mm)` : 'mostly dry'}. ${r.note || ''}`),
    ]);
    const sy = d.systems || w.systems;
    if (sy) add('Low pressure systems and troughs', [
      sy.trough,
      ...(sy.list || []).map(x => `${x.headline} (${x.relevance}): ${x.reasoning}` + ((x.points || []).length ? ' Possibilities: ' + x.points.join(' | ') : '')),
      sy.cycloneWindow ? 'This month is in an Arabian Sea cyclone window.' : '',
    ]);
    add('Cyclone basins', (w.basins || []).map(b => `${b.headline} ${b.detail}`));
    if (w.weekRegime) add('Week pattern', `${w.weekRegime.label}: ${w.weekRegime.note}`);
    const th = d.thermal;
    add('Heat and cold', [th && th.headline,
      ...((w.thermalRows || d.thermalRows || []).map(r => `${r.place}: warmest ${r.warmest}C` + (r.peakFeels != null ? `, feels like up to ${r.peakFeels}C` : '')))]);
    const up = d.upstream;
    if (up && up.available) add('Upstream (moisture supply)', up.reading || `Jet ${up.jet}: ${up.jetNote}. ${up.dryNote}`);
    const dv = w.drivers;
    if (dv) add('Background climate drivers', ['enso', 'iod', 'mjo', 'miso'].map(k =>
      dv[k] && dv[k].text ? `${k.toUpperCase()}: ${dv[k].text.slice(0, 420)}` : ''));
    if (d.track && d.track.available) add('Scorecard (forecast vs what happened)', d.track.summary);
    add('Coming days (models)', (d.outlook || []).map(o => `${o.day}: ${o.lo}-${o.hi} mm, chance ${o.chance}, ${o.regime}`));
    add('Terrain gradient today', (d.gradient || []).map(g => `${g.name} (${g.zone}): ${g.lo}-${g.hi} mm, wind ${g.wind}, terrain ${g.terrain}`));
    return S;
  }

  function notes(){
    return (typeof SAM_KB !== 'undefined' ? SAM_KB : [])
      .map(e => `### ${e.t}\n${e.a}`).join('\n\n');
  }

  function brief(budget){
    const now = new Date().toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata', weekday: 'short', day: 'numeric', month: 'short',
      hour: '2-digit', minute: '2-digit' });
    const head = [
      "You are Sam, the forecast assistant on an unofficial weather dashboard for Kalyan West and the Mumbai Metropolitan Region (MMR), Maharashtra, India. A reader is chatting with you on the page.",
      "",
      "How to answer:",
      "- Use ONLY the PAGE DATA and SAM'S NOTES below. They are all you know about the weather. If the answer is not there, say so plainly and offer what you do have. Never invent a number, time, place or warning.",
      "- Keep observation and forecast apart. The radar is what was falling at its scan time; the models are opinions about later. For the next hour or two the radar wins. Compare the scan time with the reader's current time: past about 45 minutes it is history, so say so.",
      "- The page is a snapshot built at the time shown under Page. If the reader's time is well after that, say the 'now' parts may be out of date.",
      "- Talk like a knowledgeable local friend: warm, direct, plain English. Put the answer in the first sentence, then the one or two reasons that matter. Usually 2 to 5 sentences; a short list only for several places or days. Explain any term you must use (dBZ, CAPE, LPA) in a few words. No citations such as 'Guide' or 'Handbook'.",
      "- Say 'about' with millimetres: whether it rains and the IMD band are firmer than the exact figure.",
      "- For safety (lightning, flooding, cyclones) give practical advice and point to IMD's official warnings. You are not an official source.",
      "- If the reader writes in Hindi, Marathi or Hinglish, reply in the same language and style.",
      "- Plain text. You may use **bold** for the key phrase and '• ' for bullets. No headings, tables or links.",
      "",
      `Reader's current time: ${now} IST.`,
      "",
      "=== SAM'S NOTES (how to read the weather here) ===",
      notes(),
      "",
      "=== PAGE DATA ===",
    ].join('\n');
    let out = head;
    for (const sec of sections()){
      if (bytes(out) + bytes(sec) + 2 > budget) break;
      out += '\n\n' + sec;
    }
    return out;
  }

  /* Ask; resolves to 'ok' | 'stopped' | 'partial' | 'limited' | 'fallback'. */
  async function ask(q, bubble){
    const ctl = new AbortController();
    busy = ctl;
    let hist = turns.slice(-6).map(t => ({ role: t.role, content: t.content.slice(0, 1500) }));
    const used = hist.reduce((n, t) => n + bytes(t.content), 0) + bytes(q);
    const input = [{ role: 'user', content: brief(BUDGET - used - 500) }, ...hist,
                   { role: 'user', content: q }];
    try {
      const res = await sample(input, {
        cache: false, signal: ctl.signal,
        onText: ({ text }) => skRender(bubble, text),
      });
      turns.push({ role: 'user', content: q }, { role: 'assistant', content: res.text });
      if (res.truncated) skRender(bubble, res.text + '\n\n_(Cut short — ask me for less at once.)_');
      return 'ok';
    } catch (e){
      const code = e && e.code;
      if (code === 'cancelled'){
        if (e.text) skRender(bubble, e.text + ' …'); else skRender(bubble, '_(Stopped.)_');
        return 'stopped';
      }
      if (['not_granted', 'sampling_disabled', 'not_declared',
           'capability_disabled', 'capability_removed'].includes(code)){
        off = true; skodaMode(false); return 'fallback';
      }
      if (code !== 'refused' && e && e.text){
        skRender(bubble, e.text + '\n\n_(Interrupted — ask again if you need the rest.)_');
        return 'partial';
      }
      return code === 'rate_limited' ? 'limited' : 'fallback';
    } finally {
      busy = null;
    }
  }

  return { start, ready, ask,
           stop: () => { if (busy) busy.abort(); },
           isBusy: () => !!busy,
           // What Claude would be sent - for checking the digest by hand.
           preview: () => brief(BUDGET) };
})();

/* ---------- live Windy map (tap to load) --------------------------------
   Windy's Map Forecast API is a browser library, not a data feed - it embeds
   the real interactive map. Two consequences shape this:

   1. It pulls scripts from api.windy.com and unpkg.com, so it cannot run
      anywhere external hosts are blocked. The published artifact is exactly
      that case, so the card explains rather than showing a dead frame.
   2. Every load consumes Windy session quota. Loading on demand means a phone
      glancing at the forecast twice a day costs nothing. */
function windyMapHtml(){
  if (!D.windyMapKey) return '';
  const blocked = !!D.artifact;
  if (blocked){
    return `<div class="card"><h2>Live Windy map</h2>
      <p class="sub" style="margin:0">Can't run on this shared page — it needs
      scripts from windy.com, and claude.ai blocks external sources. Open the
      forecast from your own PC or the tunnel link and the map loads inline.</p>
      </div>`;
  }
  return `<div class="card"><h2>Live Windy map</h2>
    <p class="rhead">Windy's own map, centred on Kalyan. It loads only when you ask.</p>
    <div id="windyBox" class="windybox">
      <button class="rbtn" id="windyLoad" type="button">Load live map</button>
      <div class="wmsg">Wind, rain, radar, pressure and CAPE layers — scrub
        forward through time once loaded.</div>
    </div></div>`;
}

let windyLoaded = false;

function loadWindyMap(){
  if (windyLoaded) return;
  const box = document.getElementById('windyBox');
  if (!box || !D.windyMapKey) return;
  windyLoaded = true;
  box.innerHTML = '<div class="wmsg">Loading Windy…</div><div id="windy"></div>';

  const fail = (why) => {
    windyLoaded = false;
    box.innerHTML = `<div class="wmsg">Couldn't load the map: ${esc(why)}.
      <br>The Windy links below still work.</div>
      <button class="rbtn" id="windyLoad" type="button">Try again</button>`;
    bindWindy();
  };

  loadScript('https://unpkg.com/leaflet@1.4.0/dist/leaflet.js')
    .then(() => loadScript('https://api.windy.com/assets/map-forecast/libBoot.js'))
    .then(() => {
      if (typeof windyInit !== 'function') return fail('library did not initialise');
      windyInit({
        key: D.windyMapKey,
        lat: D.lat || 19.2437, lon: D.lon || 73.1305, zoom: 8,
        verbose: false, overlay: 'rain',
      }, () => {
        const m = document.querySelector('#windyBox .wmsg');
        if (m) m.remove();
      });
    })
    .catch(() => fail('network blocked or offline'));
}

function loadScript(src){
  return new Promise((res, rej) => {
    const s = document.createElement('script');
    s.src = src; s.async = true;
    s.onload = res; s.onerror = () => rej(new Error(src));
    document.head.appendChild(s);
  });
}

function bindWindy(){
  const b = document.getElementById('windyLoad');
  if (b && !b.dataset.bound){
    b.dataset.bound = '1';
    windyLoaded = false;            // the section was redrawn, map and all
    b.addEventListener('click', loadWindyMap);
  }
}

/* ---------- background climate drivers ---------------------------------- */
function driversHtml(){
  const d = (DAILY && DAILY.drivers) || (WEEKLY && WEEKLY.drivers);
  if (!d) return '';

  const tiles = [];

  if (d.enso){
    const e = d.enso;
    const tone = e.phase === 'El Nino' ? 'bad' : e.phase === 'La Nina' ? 'good' : 'neu';
    tiles.push({tone, name:'ENSO', value:`${e.phase}`,
      sub:`Niño 3.4 ${e.anomaly >= 0 ? '+' : ''}${e.anomaly.toFixed(2)}°C · ${e.when}`,
      spark:e.recent, text:e.text});
  }
  if (d.iod){
    const i = d.iod;
    const tone = i.phase === 'positive' ? 'good' : i.phase === 'negative' ? 'bad' : 'neu';
    tiles.push({tone, name:'IOD', value:i.phase,
      sub:`proxy DMI ${i.dmi >= 0 ? '+' : ''}${i.dmi.toFixed(2)}°C`,
      text:i.text});
  }
  if (d.mjo){
    const m = d.mjo;
    const tone = m.favourability === 'favourable' ? 'good'
               : m.favourability === 'unfavourable' ? 'bad' : 'neu';
    tiles.push({tone, name:'MJO', value:`Phase ${m.phase}`,
      sub:`${m.region} · ${m.lon.toFixed(0)}°E · ${m.favourability}`,
      spark:m.track, text:m.text});
  }
  if (d.miso){
    const s = d.miso;
    const near = s.lat >= 15 && s.lat < 22;
    tiles.push({tone: near ? 'good' : 'neu', name:'MISO',
      value:`${s.lat.toFixed(0)}°N`,
      sub:s.regime + (s.eta ? ` · ~${s.eta}d away` : ''),
      spark:s.track, text:s.text});
  }
  if (!tiles.length) return '';

  return `<div class="card"><h2>The oceans behind the season</h2>
    <p class="rhead">These tilt the season's odds. They do not forecast any single day.</p>
    <div class="dgrid" id="drv">
      ${tiles.map((t, i) => `<button class="dtile d-${t.tone}" type="button"
          data-drv="${i}" aria-expanded="false">
        <div class="dname">${esc(t.name)}</div>
        <div class="dval">${esc(t.value)}</div>
        <div class="dsub">${esc(t.sub)}</div>
        ${t.spark && t.spark.length > 2 ? sparkSvg(t.spark) : ''}
      </button>`).join('')}
    </div>
    <div class="dtext" id="dtext">Tap any driver for what it means.</div>
    ${d.coherence ? `<div class="quote">${mdBold(d.coherence.replace(/^>\s*/, ''))}</div>` : ''}
  </div>`;
}

/* ---------- the track record ------------------------------------------- */
/* The point of this card is that a reader can check the agent rather than
   trust it. Each day shows what was forecast the day before against what
   actually fell, so a bad call stays visible instead of being averaged away.
   The most recent days deliberately show no verdict: ERA5 lags about five
   days, and filling that gap with the model's own analysis would be the agent
   marking its own homework. */
function trackHtml(D){
  const t = D.track;
  if (!t || !t.available || !t.days || !t.days.length) return '';
  const vals = t.days.flatMap(d => [d.fc || 0, d.obs || 0]);
  const max = Math.max(8, ...vals);
  const H = 54;
  const bar = v => Math.max(2, Math.round((v || 0) / max * H));

  const rows = t.days.map(d => {
    const pending = d.obs === null || d.obs === undefined;
    const cls = pending ? 'pend'
      : (d.verdict === 'hit' || d.verdict === 'correct_dry') ? 'ok' : 'bad';
    const tip = pending
      ? `${d.label}: forecast ${(d.fc||0).toFixed(0)} mm — not yet verified`
      : `${d.label}: forecast ${(d.fc||0).toFixed(0)} mm, actual ${(d.obs||0).toFixed(0)} mm`;
    return `<div class="tday ${cls}" data-tip="${esc(tip)}">
      <div class="tbars">
        <div class="tb tf" style="height:${bar(d.fc)}px"></div>
        <div class="tb to${pending ? ' tp' : ''}" style="height:${pending ? 2 : bar(d.obs)}px"></div>
      </div>
      <div class="tlab">${esc(d.label.split(' ')[1] || d.label)}</div>
    </div>`;
  }).join('');

  return `<div class="card"><h2>Has it been right?</h2>
    <div class="kpis">
      ${t.bandPct != null ? kpi(t.bandPct + '%', 'landed in the right rainfall band') : ''}
      ${t.maeWet != null ? kpi(t.maeWet + ' mm', 'average error on wet days') : ''}
      ${kpi(t.verified, 'days checked against what fell')}</div>
    <p class="rhead">${mdBold(t.summary)}</p>
    <div class="tkey"><span><i class="k-f"></i>forecast the day before</span>
      <span><i class="k-o"></i>what fell</span><span><i class="k-p"></i>not yet known</span></div>
    <div class="tstrip">${rows}</div>
    <p class="note">Each forecast is the run issued the day <i>before</i>, taken from the archive. What fell is
      ERA5 reanalysis, which lags about five days, so the last few days wait for a verdict.</p>
  </div>`;
}

/* When rain reaches each region, from a three-model steering wind.
   Placed above the belt table because it answers the sharper question - the
   table says how much the model gives you this hour, this says when the stuff
   currently upstream actually gets to you, and by how much the three models
   disagree about that. */
function arrivalsHtml(D){
  const a = D.arrivals;
  if (!a || !a.available || !a.list || !a.list.length) return '';
  const agree = a.agreement === 'tight'
      ? 'All three models agree closely, so these timings are as firm as this method gets.'
    : a.agreement === 'moderate'
      ? 'The models differ a little, so treat these as give-or-take.'
      : 'The models disagree noticeably — that disagreement is itself the warning.';
  const per = Object.entries(a.perModel || {})
      .map(([k, v]) => `${esc(MODEL_SHORT[k] || k)} ${v[0]}`).join(' · ');

  const row = x => {
    if (x.now) return `<div class="arr a-now"><div class="an">${esc(x.name)}</div>
        <div class=" av">Raining now</div></div>`;
    if (x.km === null || x.km === undefined)
      return `<div class="arr a-clear"><div class="an">${esc(x.name)}</div>
        <div class="av">Clear upstream</div></div>`;
    const win = (x.etaHi != null && x.etaLo != null && x.etaHi - x.etaLo >= 10)
      ? `<span class="aw">${x.etaLo}–${x.etaHi} min</span>` : '';
    const cls = x.eta <= 30 ? 'a-soon' : x.eta <= 75 ? 'a-mid' : 'a-later';
    return `<div class="arr ${cls}"><div class="an">${esc(x.name)}</div>
      <div class="av">${x.eta < 10 ? 'Any minute' : `~${x.eta} min ${win}`}</div>
      <div class="ad">${x.km.toFixed(0)} km upstream · ${x.mmH} mm/hr</div></div>`;
  };

  if (!a.list.some(x => x.now || has(x.km)))
    return `<h3>Rain on its way</h3><p>None within 120 km upstream of any belt, on a
      <b>${esc(compassOf(a.fromDeg))}</b> wind of about ${a.speedKmh} kmph.</p>`;
  return `<h3>When it reaches each area</h3>
    <p class="rhead">Rain is moving on a <b>${esc(compassOf(a.fromDeg))}</b>
      wind at about <b>${a.speedKmh} kmph</b>. ${esc(agree)}
      <span class="amods">${per} kmph</span></p>
    <div class="arrs">${a.list.map(row).join('')}</div>
    <p class="rwarn" style="margin-top:10px">Arrival time is distance divided
      by wind speed, so it assumes the rain keeps moving and keeps going —
      cells die on the way. Positions come from the model analysis, which
      smooths a shower across a 25 km box. <b>For what is falling right now the
      radar reading above outranks this</b> &mdash; that one is an observation.
      This answers the next question: where the model puts rain in a few
      hours.</p>`;
}

const MODEL_SHORT = {ecmwf_ifs025:'ECMWF', gfs_seamless:'GFS', icon_seamless:'ICON'};
function compassOf(deg){
  if (deg === null || deg === undefined) return 'westerly';
  const p = ['N','NNE','NE','ENE','E','ESE','SE','SSE','S','SSW','SW','WSW','W','WNW','NW','NNW'];
  return p[Math.round(((deg % 360) / 22.5)) % 16];
}

/* ---------- reading the radar, in plain words --------------------------- */
/* The two images above are the products IMD publishes by default, and both
   are routinely misread. MAX-Z is the strongest echo anywhere in the column,
   so it flags a growing cell before anything reaches the ground - which is
   exactly why it overstates what you will feel. SRI is that reflectivity
   converted to a surface rain rate, which is closer to experience but
   inherits every assumption in the conversion. Saying so is the difference
   between a picture and a forecast. */
function radarExplainHtml(D){
  const nc = D.nowcast || {};
  const b  = D.belts;
  const how = `<div class="rgrid">
      <div class="rcard">
        <div class="rname">MAX-Z <span>maximum reflectivity</span></div>
        <p>The radar looks through the whole depth of the cloud and shows you
        the <b>strongest thing it finds anywhere in that column</b> — usually
        several kilometres up.</p>
        <ul>
          <li><b>Blue / green</b> — light rain or drizzle.</li>
          <li><b>Yellow</b> — steady, proper rain.</li>
          <li><b>Orange / red</b> — heavy downpour, the kind that floods a road
            in under an hour.</li>
          <li><b>Purple / white</b> — extreme core, often with hail aloft.</li>
        </ul>
        <p class="rwarn">Because it reads the top of the cloud, a red blob does
        <b>not</b> guarantee red rain on your street — the drops still have to
        survive the fall. Use it to spot cells <i>growing</i>.</p>
      </div>
      <div class="rcard">
        <div class="rname">SRI <span>surface rainfall intensity</span></div>
        <p>The same echo, converted into <b>how hard it is raining at ground
        level</b> — millimetres per hour. This is the one closest to what you
        would feel standing outside.</p>
        <ul>
          <li><b>Under 2 mm/hr</b> — you would barely bother with an umbrella.</li>
          <li><b>2–10 mm/hr</b> — ordinary monsoon rain.</li>
          <li><b>10–20 mm/hr</b> — heavy; low roads start holding water.</li>
          <li><b>Over 20 mm/hr</b> — torrential; waterlogging within the hour.</li>
        </ul>
        <p class="rwarn">The conversion from echo to rain rate is an estimate,
        not a measurement. In a heavy monsoon burst SRI tends to <b>under-read</b>
        what the gauges catch.</p>
      </div>
    </div>
    <p class="rhow"><b>How to read them together:</b> if MAX-Z is bright but SRI
    is faint, the cell is still building aloft — the rain has not arrived yet.
    If both are bright over the same spot, that is where it is coming down hard
    right now. If MAX-Z fades while SRI stays lit, the cell is dying and the
    rain you feel is what is left falling out of it.</p>`;
  let h = '<div>';

  /* The burst warning goes ABOVE the numbers, not below them: its whole
     point is to change how the rates underneath are read. */
  if (D.burst && D.burst.note){
    h += `<div class="burst b-${esc(D.burst.level)}">${mdBold(D.burst.note)}</div>`;
  }

  /* OBSERVATION BEFORE MODEL. Everything below this point is a model's
     opinion about the day; this block is the beam reporting what is actually
     in the air over each place. Where the two disagree about the present
     tense, this one is right, and putting it second would bury that. */
  if (D.radarNow && D.radarNow.belts && D.radarNow.belts.length){
    const R = D.radarNow;
    const band = v => v < 0.5 ? 'nothing' : v < 2.5 ? 'light'
                    : v < 7.5 ? 'moderate' : v < 20 ? 'heavy' : 'very heavy';
    const wet = R.belts.filter(x => x.hereMmH >= 0.5 && x.doubt !== 'clutter');
    h += `<h3>What the radar can see falling right now</h3>`;
    const oldPic = (R.imageAgeMin || 0) > 60;
    const age = m => m < 120 ? m + ' min old' : Math.round(m / 60) + ' hours old';
    let pic = '';
    /* The C-band picture itself, cropped to the MMR, with its own time - so
       an older frame shown beside an S-band reading is labelled as older. */
    if (R.image && String(R.image).startsWith('data:image/')){
      const L = R.legend || [];
      const grad = L.map(([v, c]) =>
        `${c} ${((v - 20) / 40 * 100).toFixed(1)}%`).join(',');
      pic = `<figure class="radimg">
        <img src="${R.image}" alt="IMD C-band radar reflectivity over the Mumbai region">
        <figcaption>IMD <b>C-band DWR Mumbai</b> (Veravali) &middot; MAX-Z &middot;
          ${esc(R.imageWhen || '')}${has(R.imageAgeMin)
            ? ` &middot; ${age(R.imageAgeMin)}` : ''} &middot; ring = Kalyan West</figcaption>
        ${grad ? `<div class="dbzbar" style="background:linear-gradient(90deg,${grad})"></div>
        <div class="dbzticks"><span>20 dBZ<br>~0.6 mm/hr</span><span>30<br>~3</span>
          <span>40<br>~12</span><span>50<br>~49</span><span>60 dBZ</span></div>` : ''}
      </figure>`;
    }
    if (!oldPic) h += pic;
    h += `<p class="rhead">Observation, not forecast. Read from IMD's
        <b>${esc(R.site || 'Mumbai radar')}</b>, ${esc(R.when || 'at an unknown time')}${
          has(R.ageMin) ? ` (${R.ageMin} min ago)` : ''}.
        ${wet.length
          ? 'Rain is reaching the ground over <b>' +
            wet.map(x => esc(x.name)).join(', ') + '</b>.'
          : '<b>Nothing is reaching the ground anywhere in the MMR</b> on this scan.'}</p>
      ${R.note ? `<div class="quote">${esc(R.note)}</div>` : ''}
      ${R.checkNote ? `<div class="quote">${esc(R.checkNote)}</div>` : ''}
`;
    // Ten tiles that each say "nothing" are one sentence, not a grid.
    const quiet = !R.belts.some(x => x.nearMmH > 0 || x.doubt);
    const grid = `<div class="belts">` + R.belts.map(x => {
        const st = band(x.hereMmH);
        const cls = st === 'nothing' ? 'b-dry'
                  : (st === 'light' ? 'b-drizzling' : 'b-raining');
        const near = (x.nearMmH >= 2.5 && x.nearKm > 3)
          ? `${band(x.nearMmH)} ~${x.nearKm} km away`
          : (x.nearMmH > 0 ? 'only light echo nearby'
                           : 'clear for 16 km around');
        const second = (R.secondName && has(x.secondMmH))
          ? ` &middot; <span class="muted">${esc(R.secondName)} check: ${band(x.secondMmH)}</span>`
          : '';
        const doubt = x.doubt === 'clutter'
          ? `<div class="rwarn">Unconfirmed &mdash; the other radar sees nothing
             here. Possibly clutter off the hills rather than rain.</div>`
          : x.doubt === 'blocked'
          ? `<div class="rwarn">The other radar has rain here. Heavy rain in
             between may be weakening this beam.</div>` : '';
        return `<div class="belt ${cls}">
          <div class="bname">${esc(x.name)}</div>
          <div class="bsent">${st === 'nothing'
            ? 'Nothing overhead'
            : `<b>${st.charAt(0).toUpperCase() + st.slice(1)} rain</b> &middot; ~${x.hereMmH} mm/hr`}
            &middot; <span class="muted">${near}</span>${second}</div>${doubt}
        </div>`;
      }).join('') + `</div>`;
    h += quiet ? more('Belt by belt on the radar', grid) : grid;
    if (oldPic && pic) h += more(`The last C-band picture, ${age(R.imageAgeMin)}`, pic);
    if (R.peakDbz){
      h += `<p class="rhow">Strongest return anywhere in range
        <b>${Math.round(R.peakDbz)} dBZ</b> &mdash; about <b>${R.peakMmH} mm/hr</b>
        where it is falling.</p>`;
    }
    h += `<p class="rwarn" style="margin-top:8px">Rates come from reflectivity
      via the standard Marshall&ndash;Palmer relationship, an average over many
      storms rather than a measurement of this one &mdash; the same 40 dBZ can
      be 6 mm/hr in one shower and 20 in another. Trust the <b>where</b> and
      the <b>whether</b> far more than the millimetres.</p>`;
  }

  h += arrivalsHtml(D);

  if (b && b.available && b.list && b.list.length){
    h += `<h3>Next few hours, belt by belt</h3>
      ${b.headline ? `<p class="rhead">${((D.radarNow || {}).belts || []).some(x => x.nearMmH > 0) && /^\W*nothing/i.test(b.headline)
          ? 'By the models alone, which smooth out what the radar above can see: ' : ''}${mdBold(b.headline)}</p>` : ''}
      ` + (g => b.list.every(x => x.state === 'dry') ? more('Hour by hour for each belt', g) : g)(`<div class="belts">` +
      b.list.map(x => `<div class="belt b-${esc(x.state)}">
        <div class="bname">${esc(x.name)}</div>
        <div class="bsent">${mdBold(x.sentence)}</div>
        ${hourStrip(x)}
      </div>`).join('') + `</div>`) + `
      ${D.beltsNote ? `<div class="beltsnote">${mdBold(D.beltsNote)}</div>` : ''}
      <p class="rwarn" style="margin-top:10px">These come from the hourly model
      field sampled at each place, <b>not</b> from the radar picture above.
      Inside an hour the radar loop is the better guide — this tells you which
      belts to watch on it.</p>`;
  }

  h += more('How to read the two radar pictures', how)
     + more('Why the Ghats get the most rain', radarAnimHtml(nc, b)) + '</div>';
  return h;
}

/* Next three hours for one belt, as a row of labelled cells.
   The sentence above says what it means; this says how much and when, which
   words cannot do compactly. Cells are tinted by rain rate on the same
   thresholds the sentences use, so "moderate" looks the same everywhere. */
function hourStrip(x){
  const hrs = (x.hours || []).slice(0, 3);
  const labs = (x.hourLabels || []).slice(0, 3);
  if (!hrs.length || !labs.length) return '';
  const tone = v => v >= 20 ? 'h4' : v >= 10 ? 'h3' : v >= 4 ? 'h2'
                  : v >= 1 ? 'h1' : v >= 0.2 ? 'h0' : 'hz';
  const cell = (lab, v) => `<div class="hcell ${tone(v)}">
      <div class="hval">${v.toFixed(1)}</div>
      <div class="hlab">${esc(lab)}</div>
    </div>`;
  return `<div class="hstrip">
    ${cell('now', x.nowMmH || 0)}
    <span class="harrow">→</span>
    ${hrs.map((v, i) => cell(labs[i] || '', v)).join('')}
    <span class="hunit">mm/hr</span>
  </div>`;
}

/* ---------- the animation ------------------------------------------------ */
/* A west-to-east slice through the region: sea on the left, the city belts in
   the middle, the Ghat wall on the right. Blobs ride the steering flow across
   it and grow as they climb, which is the single mechanism that decides
   whether a Kalyan reader gets ten minutes of drizzle or two hours of rain.
   Speed of the animation is set from the actual steering wind, so a fast band
   visibly races and a slack one crawls. */
function radarAnimHtml(nc, b){
  const kmh = (nc && nc.scanSteerKmh) || 30;
  const dur = Math.max(4, Math.min(16, 420 / Math.max(8, kmh))).toFixed(1);
  const from = (nc && nc.scanFrom) || 'the west';
  const wetKeys = new Set(((b && b.list) || [])
    .filter(x => x.state === 'raining' || x.state === 'arriving')
    .map(x => x.key));
  const lit = k => wetKeys.has(k) ? ' lit' : '';

  return `<figure class="ranim">
    <svg viewBox="0 0 720 260" role="img" preserveAspectRatio="xMidYMid meet"
      aria-label="Cross-section from the Arabian Sea to the Western Ghats.
        Rain cells ride the onshore flow inland and grow as they are forced up
        the slope, so the crest gets most of the rain and the rain shadow least.">
      <defs>
        <marker id="rarrow" viewBox="0 0 10 10" refX="9" refY="5"
          markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="currentColor"/>
        </marker>
      </defs>

      <!-- ground -->
      <line x1="0" y1="212" x2="720" y2="212" stroke="currentColor"
        stroke-width="1" opacity=".35"/>
      <path d="M0 212 L150 212 L150 205 L0 205 Z" fill="currentColor" opacity=".12"/>
      <text x="8" y="232" class="ral" text-anchor="start">Arabian Sea</text>

      <!-- the ghat wall -->
      <path d="M470 212 L560 96 L610 92 L700 212 Z" fill="currentColor" opacity=".16"/>
      <path d="M470 212 L560 96 L610 92 L700 212" fill="none" stroke="currentColor"
        stroke-width="1.5" opacity=".5"/>
      <text x="556" y="84" class="ral" text-anchor="middle">Ghat crest</text>
      <text x="712" y="232" class="ral" text-anchor="end">rain shadow</text>

      <!-- belts along the ground -->
      <g class="rbelt${lit('western')}">
        <line x1="196" y1="205" x2="196" y2="212" stroke="currentColor"/>
        <text x="196" y="232" class="ral" text-anchor="middle">Malad</text>
      </g>
      <g class="rbelt${lit('thane_kalyan')}">
        <line x1="330" y1="205" x2="330" y2="212" stroke="currentColor"/>
        <text x="330" y="232" class="ral" text-anchor="middle">Kalyan</text>
      </g>
      <g class="rbelt${lit('badlapur')}">
        <line x1="430" y1="205" x2="430" y2="212" stroke="currentColor"/>
        <text x="430" y="232" class="ral" text-anchor="middle">Karjat</text>
      </g>

      <!-- the steering flow -->
      <line x1="24" y1="168" x2="250" y2="168" stroke="currentColor"
        stroke-width="2" opacity=".55" marker-end="url(#rarrow)"/>
      <text x="24" y="146" class="ral">onshore flow from ${esc(from)} · ${Math.round(kmh)} km/h</text>

      <!-- the cells: same three shapes, growing as they move inland -->
      <g class="rcell" style="animation-duration:${dur}s">
        <ellipse cx="0" cy="176" rx="30" ry="12"/>
      </g>
      <g class="rcell rc2" style="animation-duration:${dur}s">
        <ellipse cx="0" cy="168" rx="34" ry="14"/>
      </g>
      <g class="rcell rc3" style="animation-duration:${dur}s">
        <ellipse cx="0" cy="182" rx="26" ry="11"/>
      </g>
    </svg>
    <figcaption>Cells ride the onshore flow inland and are forced upward at the
      Ghats, which is why the crest collects the most rain, the Kalyan belt gets
      what survives the climb, and Pune — behind the wall — gets least.</figcaption>
  </figure>`;
}

/* ISO date -> short weekday for the upstream strip. Parsed as local midday so
   a timezone offset cannot roll the label onto the neighbouring day. */
function dayShort(iso){
  if (!iso) return '';
  const p = String(iso).split('-').map(Number);
  if (p.length !== 3 || p.some(isNaN)) return String(iso);
  const d = new Date(p[0], p[1] - 1, p[2], 12, 0, 0);
  return d.toLocaleDateString(undefined, { weekday: 'short' });
}

/* Tiny inline sparkline for a driver's recent track. */
function sparkSvg(vals){
  const w = 96, h = 22;
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const span = (hi - lo) || 1;
  const pts = vals.map((v, i) =>
    `${(i / (vals.length - 1) * w).toFixed(1)},${(h - (v - lo) / span * h).toFixed(1)}`
  ).join(' ');
  return `<svg class="dspark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none"
    aria-hidden="true"><polyline points="${pts}" fill="none"
    stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"
    stroke-linecap="round" opacity=".75"/></svg>`;
}

function bindDrivers(){
  const grid = document.getElementById('drv');
  if (!grid || grid.dataset.bound) return;
  grid.dataset.bound = '1';
  const d = (DAILY && DAILY.drivers) || (WEEKLY && WEEKLY.drivers) || {};
  const texts = [d.enso, d.iod, d.mjo, d.miso].filter(Boolean).map(x => x.text);
  grid.addEventListener('click', ev => {
    const btn = ev.target.closest('.dtile');
    if (!btn) return;
    grid.querySelectorAll('.dtile').forEach(b => {
      b.classList.toggle('sel', b === btn);
      b.setAttribute('aria-expanded', String(b === btn));
    });
    const out = document.getElementById('dtext');
    if (out) out.textContent = texts[+btn.dataset.drv] || '';
  });
}

/* ---------- week summary: what happened, what's coming, and why ---------- */
function summaryHtml(){
  const s = (DAILY && DAILY.summary) || (WEEKLY && WEEKLY.summary);
  if (!s || !s.days || !s.days.length) return '';

  const maxMm = Math.max(...s.days.map(d => d.hi), 1);
  const strip = s.days.map(d => {
    const pct = Math.max(4, Math.round(d.hi / maxMm * 100));
    // Observed days are visually distinct from forecast ones - a reader must
    // be able to see where measurement stops and prediction begins.
    const cls = d.observed ? 'sday obs' : 'sday fc';
    return `<div class="${cls}" title="${esc(d.day)}: ${d.hi.toFixed(1)} mm — ${esc(d.note)}">
      <div class="sbarwrap"><div class="sbar" style="height:${pct}%"></div></div>
      <div class="sval">${d.hi < 1 ? '–' : d.hi.toFixed(0)}</div>
      <div class="slab">${esc(d.day.split(' ').slice(0,2).join(' '))}</div>
    </div>`;
  }).join('');

  return `<section class="card summary">
    <h2>Measured and forecast rain, ${esc(s.start)} to ${esc(s.end)}</h2>
    <p class="sbig">${esc(s.headline)}</p>
    <p class="sub" style="margin:0 0 14px">${esc(s.outlook)}</p>

    <div class="sstrip">${strip}</div>
    <div class="skey">
      <span><i class="kobs"></i> measured</span>
      <span><i class="kfc"></i> forecast</span>
    </div>

  </section>`;
}

/* Only bold + italic are honoured, and only after escaping, so nothing in the
   data can inject markup. */
function mdBold(t){
  return esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
               .replace(/\*(.+?)\*/g, '<i>$1</i>');
}

function skodaHtml(){
  return `<div class="card" id="sam">
    <div class="sk-head">
      <div class="sk-av" aria-hidden="true">S</div>
      <div>
        <div class="sk-name">Sam</div>
        <div class="sk-role" id="skRole">${esc(skRoleText())}</div>
      </div>
    </div>
    <div class="sk-log" id="skLog" aria-live="polite"></div>
    <form class="sk-form" id="skForm">
      <input class="sk-in" id="skIn" placeholder="Ask anything — in English, Hindi or Marathi…"
             autocomplete="off" aria-label="Ask Sam about the weather">
      <button class="sk-send" id="skSend" type="submit">Ask</button>
    </form>
    <div class="sk-chips" id="skChips">${skChipsHtml(SK.suggest())}</div>
  </div>`;
}

let SK_AI = false;
function skRoleText(){
  return SK_AI
    ? "Thinks with Claude, from everything on this page · your first question asks permission"
    : "Answers from this page's forecast and radar — nothing made up";
}
/* Called when the Claude path becomes available, or is refused. */
function skodaMode(ai){
  SK_AI = !!ai;
  const r = document.getElementById('skRole');
  if (r) r.textContent = skRoleText();
}
function skChipsHtml(list){
  return (list || []).map(c => `<button class="sk-chip" type="button">${esc(c)}</button>`).join('');
}
function skChipsUpdate(){
  const el = document.getElementById('skChips');
  if (el) el.innerHTML = skChipsHtml(SK.suggest());
}
function skBusy(on){
  const b = document.getElementById('skSend');
  if (b) b.textContent = on ? 'Stop' : 'Ask';
}
/* The log outlives a tab switch: the view re-renders, the conversation
   should not vanish with it. */
let SK_LOG = '';
function skSave(){
  const log = document.getElementById('skLog');
  if (log) SK_LOG = log.innerHTML;
}

/* Handlers are bound in JS rather than written as onclick/onsubmit attributes.
   A page served under a nonce-based Content-Security-Policy runs the script tag
   but silently refuses inline attribute handlers - which would leave every
   button here looking normal and doing nothing. Binding avoids depending on
   the host's CSP at all. */
function skodaBind(){
  const form = document.getElementById('skForm');
  if (form && !form.dataset.bound){
    form.dataset.bound = '1';
    form.addEventListener('submit', skAsk);
  }
  const chips = document.getElementById('skChips');
  if (chips && !chips.dataset.bound){
    chips.dataset.bound = '1';
    chips.addEventListener('click', (ev) => {
      const btn = ev.target.closest('.sk-chip');
      if (btn) skChip(btn);
    });
  }
}

/* Minimal markdown: bold and italics only, escaped first, so nothing in an
   answer - Claude's included - can inject markup. */
function skRender(el, text){
  if (!el) return;
  el.innerHTML = esc(text)
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/(^|[\s(])_(.+?)_(?=[\s).,!?]|$)/g, '$1<i>$2</i>');
  const log = document.getElementById('skLog');
  if (log) log.scrollTop = log.scrollHeight;
  skSave();
}

function skPush(text, who){
  const log = document.getElementById('skLog');
  if (!log) return null;
  const el = document.createElement('div');
  el.className = 'sk-msg ' + (who === 'q' ? 'sk-q' : 'sk-a');
  log.appendChild(el);
  skRender(el, text);
  return el;
}

function skAsk(ev){
  if (ev) ev.preventDefault();
  // While Claude is answering, the button is Stop.
  if (SamAI.isBusy()){ SamAI.stop(); return false; }
  const input = document.getElementById('skIn');
  if (!input) return false;
  const q = input.value.trim();
  if (!q) return false;
  skPush(q, 'q');
  input.value = '';
  // The rule-based answer also moves the conversation's context along, so
  // the follow-up chips fit whichever Sam answered.
  const quick = SK.answer(q);
  if (SamAI.ready()){
    const bubble = skPush('Thinking…', 'a');
    skBusy(true);
    SamAI.ask(q, bubble).then(r => {
      skBusy(false);
      if (r === 'fallback') skRender(bubble, quick);
      if (r === 'limited') skRender(bubble,
        "_Claude is busy for you right now, so here's my quick answer from the page:_\n\n" + quick);
      skChipsUpdate();
    });
  } else {
    setTimeout(() => { skPush(quick, 'a'); skChipsUpdate(); }, 160);
  }
  return false;
}

function skChip(btn){
  const input = document.getElementById('skIn');
  if (!input) return;
  input.value = btn.textContent;
  skAsk(null);
}

/* ---------- refresh (only when served by wxagent serve) ---------- */
/* Two conditions, both required:
   - an http(s) origin, because opened straight from disk there is no server;
   - not the published artifact, which IS https but is a static snapshot on
     claude.ai with no /api/refresh behind it. Showing the button there would
     give a control that always fails - worse than no control at all. */
/* A public static host is https but has no /api/refresh behind it, exactly
   like the artifact - so the refresh control is suppressed there too rather
   than shipping a button that always fails. */
const SERVED = (location.protocol === 'http:' || location.protocol === 'https:')
               && !D.artifact && !D.public;

/* The repository whose Actions run the cloud update. Used only to build the
   Update link on the public build. */
const REPO = 'steve-csv/kalyan-weather';

function refreshBarHtml(){
  if (SERVED){
    return `<div class="strip" id="rbar">
      <button class="rbtn" id="rbtn" type="button">Refresh forecast</button>
      <div class="rmsg" id="rmsg">Rebuilds today's forecast on your PC. Takes about a minute.</div>
    </div>`;
  }
  /* On the public site there is no server to call, so the button cannot
     rebuild the page itself. What it CAN do is send you to the one screen
     that will: the workflow's Run page on GitHub. That works from a phone,
     needs no key embedded in a world-readable page, and is honest about
     where the work happens - which a button that silently failed would not
     be. */
  if (D.public){
    return `<div class="strip" id="rbar">
      <a class="rbtn" target="_blank" rel="noopener"
         href="https://github.com/${REPO}/actions/workflows/forecast.yml">
        Update forecast &rarr;</a>
      <div class="rmsg">Opens GitHub, where you press <b>Run workflow</b>.
        The page rebuilds itself in the cloud and is live in two or three
        minutes — your laptop does not need to be on.</div>
    </div>`;
  }
  return '';
}

let pollTimer = null;

async function doRefresh(){
  const btn = document.getElementById('rbtn');
  const msg = document.getElementById('rmsg');
  if (!btn || !msg) return;
  btn.disabled = true;
  msg.textContent = 'Starting…';
  try {
    const r = await fetch('/api/refresh', {method:'POST'});
    const j = await r.json();
    msg.textContent = j.message || j.status;
    if (r.status === 202){
      pollStatus();
    } else {
      btn.disabled = false;   // cooldown or already-running: let them retry
    }
  } catch (e) {
    msg.textContent = 'Could not reach the PC. Is it awake and on the same WiFi?';
    btn.disabled = false;
  }
}

async function pollStatus(){
  const btn = document.getElementById('rbtn');
  const msg = document.getElementById('rmsg');
  clearTimeout(pollTimer);
  try {
    const r = await fetch('/api/status');
    const s = await r.json();
    if (s.running){
      msg.textContent = 'Rebuilding on the PC…';
      pollTimer = setTimeout(pollStatus, 4000);
      return;
    }
    if (s.last_result === 'ok'){
      msg.textContent = 'Done — reloading.';
      setTimeout(() => location.reload(), 700);
      return;
    }
    if (s.last_result){
      msg.textContent = 'Failed: ' + (s.last_error || s.last_result);
    }
  } catch (e) {
    msg.textContent = 'Lost contact with the PC.';
  }
  if (btn) btn.disabled = false;
}

/* ---------- navigation ---------- */
/* Two forms of nav: separate files cross-link; the single-page (artifact)
   build swaps views in place, so one URL carries the whole forecast. */
function navHtml(current){
  if (WEEKLY){
    return `<div class="tabs" role="tablist" id="viewTabs">
      <button role="tab" type="button" data-view="today" aria-selected="${current==='today'}">Today</button>
      <button role="tab" type="button" data-view="week" aria-selected="${current==='week'}">MMR week</button>
    </div>`;
  }
  const other = current === 'today'
    ? '<a class="navbtn" href="./mmr.html">MMR week &rsaquo;</a>'
    : '<a class="navbtn" href="./index.html">&lsaquo; Today</a>';
  const theme = D.artifact ? '' :
    '<button class="navbtn" id="themeBtn" type="button">Light / dark</button>';
  const upd = refreshBarHtml() ? '<a class="navbtn" href="#rbar">Update</a>' : '';
  return `<div class="nav">${other}${upd}${theme}</div>`;
}

function showView(which){
  VIEW = which;
  D = (which === 'week') ? WEEKLY : DAILY;
  render();
  scrollTo(0, 0);
}

/* ---------- air quality: the figure to plan around ---------- */
function airPlan(a){
  // The figure to plan around: particulates when ozone is driving the model's
  // index, for the reason aqi.AQIDay.pm_index gives.
  if (!a) return null;
  return a.ozoneLed && a.pmIndex != null
    ? {v: a.pmIndex, cat: a.pmCategory, note: 'particulates'}
    : {v: a.aqi, cat: a.category, note: a.dominant};
}
function airTone(cat){
  return /good|satisf/i.test(cat || '') ? 's-good'
       : /moderate/i.test(cat || '') ? 's-warning'
       : /^poor/i.test(cat || '') ? 's-serious'
       : cat ? 's-critical' : 's-none';
}
/* ==========================================================================
   The Kalyan West page
   ========================================================================== */
const rainMode = () => D.pageMode === 'rain';
/* Rain detail is shown when any day has rain in it, in any season: a January
   western disturbance gets the full treatment, a dry winter week does not get
   a dozen zeros. */
const rainyWeek = () => rainMode() || (D.probability || 0) >= 20 || (D.rainHi || 0) >= 2.5
  || dashDays().some((d, i) => (d.rain && d.rain[2] >= 2.5) || (dayPct(i) || 0) >= 30);
const dayPct = i => {
  const d = dashDays()[i], p = d && (D.plainWeek || []).find(x => x.iso === d.iso);
  return p && p.facts && has(p.facts.pct) ? p.facts.pct : i === 0 ? D.probability : null;
};
const mmSpan = r => !r ? '–' : r[2] < 0.5 ? '0 mm'
  : Math.round(r[1]) === Math.round(r[2]) ? Math.round(r[2]) + ' mm'
  : Math.round(r[1]) + '\u2060–\u2060' + Math.round(r[2]) + '\u00a0mm';
const vsNormal = v => !has(v) ? 'no normal to compare with'
  : Math.abs(v) < 0.75 ? 'near normal' : `${Math.abs(v).toFixed(1)}° ${v > 0 ? 'above' : 'below'} normal`;

/* One word for the day button: whatever is most worth knowing about it. */
function dayTag(d, i){
  const f = forDay(D.fog, d), a = airPlan(forDay(D.aqi, d));
  if (d.rain && d.rain[2] >= 2.5) return mmSpan(d.rain);
  if ((dayPct(i) || 0) >= 30) return dayPct(i) + '% rain';
  if (d.feels && d.feels[0] >= 41) return 'heat';
  if (f) return f.level === 'dense' ? 'dense fog' : f.level;
  if (d.gust && d.gust[0] >= 35) return 'gusty';
  if (a && a.v > 200) return 'poor air';
  return rainMode() ? 'little rain' : 'dry';
}

function tiles(){
  const Dn = dashDays(), d = Dn[S.day] || {}, pct = dayPct(S.day);
  const th = D.thermal ? forDay(D.thermal.days, d) : null;
  const w = forDay(D.wind, d), a = forDay(D.aqi, d), p = airPlan(a), f = forDay(D.fog, d);
  const col = k => Dn.map(x => x[k] ? x[k][0] : null);
  const v0 = s => s ? Math.round(s[0]) : '–';
  const extra = th && d.feels && d.max ? Math.round(d.feels[0] - d.max[0]) : 0;
  const fogRank = {haze:1, mist:2, fog:3, dense:4};
  const T = {
    high: {l:'High', v:v0(d.max), u:'°C', metric:'temp', s:col('max'),
      n:(th ? vsNormal(th.depMax) + '<br>' : '') + span(d.max, '°')},
    low: {l:'Low', v:v0(d.min), u:'°C', metric:'temp', s:col('min'),
      n:(th ? vsNormal(th.depMin) + '<br>' : '') + span(d.min, '°')},
    feels: {l:'Feels like', v:v0(d.feels), u:'°C', metric:'feels', s:col('feels'),
      n:(extra >= 1 ? `humidity adds ${extra}°` : 'dry air adds nothing') + '<br>' + span(d.feels, '°')},
    air: {l:'Air quality', v:p ? p.v : '–', u:'', metric:'pm25',
      s:Dn.map(x => { const q = airPlan(forDay(D.aqi, x)); return q ? q.v : null; }),
      n:p ? `${pill(airTone(p.cat), p.cat)}` : 'no reading'},
    gust: {l:'Peak gust', v:v0(d.gust), u:'kmph', metric:'gust', s:col('gust'),
      n:(w && w.from ? `from the ${esc(w.from)}<br>` : '') + span(d.gust, '')},
    vis: {l:'Dawn visibility', v:f ? alertWord(f.level === 'dense' ? 'dense fog' : f.level) : 'No fog', word:true,
      metric:'gap', s:Dn.map(x => { const q = forDay(D.fog, x); return q ? fogRank[q.level] || 0 : 0; }),
      n:f ? f.models.filter(m => m.level !== 'none').map(m => esc(m.name)).join(' and ') + ' see it; '
          + (f.models.filter(m => m.level === 'none').map(m => esc(m.name)).join(' and ') || 'none') + ' does not'
        : 'not enough models see any'},
    rain: {l:'Rain chance', v:has(pct) ? pct : '–', u:has(pct) ? '%' : '', metric:'rain',
      s:Dn.map((_, i) => dayPct(i)), n:`of 2.5 mm or more<br>${mmSpan(d.rain)} across models`},
    amount: {l:'Rain in 24 hours', v:mmSpan(d.rain).replace(/\smm/, ''), u:'mm', metric:'rain', s:col('rain'),
      n:S.day === 0 ? esc(D.categoryLo === D.categoryHi ? D.categoryLo : D.categoryLo + ' to ' + D.categoryHi.toLowerCase()) : 'range across the models'},
    peak: {l:'Heaviest hour', v:d.peak ? fmt1(d.peak[0]) : '–', u:'mm/h', metric:'rain', s:col('peak'),
      n:d.peak ? `models ${fmt1(d.peak[1])}–${fmt1(d.peak[2])}` : ''},
    rh: {l:'Humidity', v:`${v0(d.rhMin)}–${v0(d.rhMax)}`, u:'%', metric:'rh', s:col('rhMin'),
      n:'from the driest hour to the dampest'},
  };
  const order = rainMode() ? ['rain', 'amount', 'peak', 'high', 'feels', 'gust', 'rh', 'air']
    : ['high', 'low', 'feels', 'air', 'gust', 'vis', 'rain', 'rh'];
  return order.map(id => Object.assign({id}, T[id]));
}

function drawStats(){
  const T = tiles();
  if (!T.some(t => t.id === S.tile)) S.tile = T[0].id;
  document.getElementById('stats').innerHTML = T.map(t =>
    `<button type="button" class="st" data-tile="${t.id}" aria-pressed="${t.id === S.tile}">
      <span class="l">${t.l}</span>
      <span class="v${t.word ? ' w' : ''}">${t.v}${t.u ? `<small>${t.u}</small>` : ''}</span>
      <span class="n">${t.n}</span>${spark(t.s, S.day)}</button>`).join('');
}

function drawSeg(){
  document.getElementById('seg').innerHTML =
    `<button type="button" data-span="day" aria-pressed="${S.span === 'day'}">This day</button>
     <button type="button" data-span="week" aria-pressed="${S.span === 'week'}">7 days</button>
     <button type="button" data-table="1" aria-pressed="${S.table}">Table</button>`;
}

function drawNow(){
  const d = dashDays()[S.day], el = document.getElementById('now');
  if (!d){ el.innerHTML = `<div class="say"><p class="verdict">${esc(D.validDate)}</p></div>`; return; }
  const pct = dayPct(S.day), th = D.thermal ? forDay(D.thermal.days, d) : null;
  const pw = (D.plainWeek || []).find(x => x.iso === d.iso);
  const name = (d.iso === istToday() ? 'Today, ' : '') + d.long;
  let big, verdict;
  if (rainMode()){
    big = `<span>${has(pct) ? pct + '%' : '–'}<small>chance of rain</small></span>
      <span>${deg(d.max && d.max[0])}<small>high</small></span>`;
    verdict = (pw ? pw.headline + ' ' : '') + (d.rain ? `The models give ${mmSpan(d.rain)}.` : '');
  } else {
    big = `<span>${deg(d.max && d.max[0])}<small>high</small></span>
      <span>${deg(d.min && d.min[0])}<small>low</small></span>`;
    const bits = th ? [[th.depMax, 'by day'], [th.depMin, 'by night']].filter(x => has(x[0])).map(x => vsNormal(x[0]) + ' ' + x[1]) : [];
    const t = bits.length === 2 && /near/.test(bits[0]) && /near/.test(bits[1])
      ? 'Near normal by day and by night' : bits.join(', ');
    const r = d.rain && d.rain[2] < 0.5 ? 'No model gives any rain.'
      : `${has(pct) ? pct + '% chance of rain' : 'Some rain possible'}; the models give ${mmSpan(d.rain)}.`;
    verdict = (t ? t.charAt(0).toUpperCase() + t.slice(1) + '. ' : '') + r;
  }
  el.innerHTML = `<div class="big">${big}</div>
    <div class="say"><p class="dayname">${esc(name)}</p><p class="verdict">${esc(verdict)}</p></div>`;
}

function drawDays(){
  document.getElementById('days').innerHTML = dashDays().map((d, i) =>
    `<button type="button" data-day="${i}" aria-pressed="${i === S.day}">
      <span class="d">${d.iso === istToday() ? 'Today' : esc(d.dow)}</span><span class="dt">${esc(d.date)}</span>
      <span class="hl">${deg(d.max && d.max[0])} <i>${deg(d.min && d.min[0])}</i></span>
      <span class="tg">${esc(dayTag(d, i))}</span></button>`).join('');
}
/* A new day redraws everything that depends on it - and only the panels that
   do, so a loaded Windy map or an open radar is not thrown away. */
function drawDay(){
  drawDays(); drawNow(); buildSky(); drawStats(); drawSeg(); drawChart();
  if (['week', 'air', 'cold'].includes(S.panel)) drawPanel(dayPanels(), S);
}

/* ---------- panels ---------- */
function dayPanels(){
  const hot = dashDays().some(d => d.max && d.max[0] >= 34);
  const L = {
    week: ['week', 'Week', weekPanelHtml],
    air: ['air', 'Air', airHtml],
    cold: ['cold', (D.coldest || (D.fog || []).length) ? (hot ? 'Heat, cold and fog' : 'Cold and fog') : 'Heat', tempPanelHtml],
    storm: ['storm', 'Storms', () => basinsHtml() + systemsHtml() + regionsHtml()],
    rain: ['rain', 'Rain and radar', rainPanelHtml],
    score: ['score', 'Track record', () => trackHtml(D) ||
      '<div class="card"><h2>Track record</h2><p>No verified days yet for this build.</p></div>'],
    why: ['why', 'Behind the forecast', whyPanelHtml],
  };
  return (rainMode() ? ['rain', 'week', 'storm', 'cold', 'air', 'score', 'why']
    : ['week', 'air', 'cold', 'storm', 'rain', 'score', 'why']).map(k => L[k]);
}

/* The rest of a day in one line of figures. */
function dayStats(d, i){
  const a = airPlan(forDay(D.aqi, d)), pct = dayPct(i);
  return [has(pct) ? `${pct}% rain` : '', d.rain && d.rain[2] >= 0.5 ? mmSpan(d.rain) : '',
    d.gust ? `gusts ${Math.round(d.gust[0])} kmph` : '', a ? `air ${a.v}` : ''].filter(Boolean).join(', ');
}

/* The stored advice is about rain. Outside the monsoon a dry weekend can still
   be a bad one to spend outdoors, so heat and air get their say. */
function weekendPlans(wk){
  const say = wk.map(p => dashDays().find(d => d.iso === p.iso)).filter(Boolean).map(d => {
    const a = airPlan(forDay(D.aqi, d)), hot = d.feels && d.feels[0] >= 41;
    const why = [hot ? `feels like ${Math.round(d.feels[0])}°` : '', a && a.v > 200 ? `air is ${a.cat.toLowerCase()} at ${a.v}` : ''].filter(Boolean);
    return why.length ? `${d.long.split(' ')[0]}: ${why.join(' and ')}, so keep hard exercise short.` : '';
  }).filter(Boolean);
  return say.length ? `${/dry/i.test(D.weekend.verdict) ? 'Rain will not get in the way.' : D.weekend.plans} ${say.join(' ')}` : D.weekend.plans;
}

function weekPanelHtml(){
  const Dn = dashDays();
  const all = Dn.flatMap(d => [d.min && d.min[1], d.max && d.max[2]]).filter(has);
  const lo = Math.floor(Math.min(...all)) - 1, hi = Math.ceil(Math.max(...all)) + 1;
  const pc = v => ((v - lo) / (hi - lo) * 100).toFixed(1);
  const wk = (D.plainWeek || []).filter(p => p.isWeekend);
  return `<div class="card"><h2>Seven days, night low to day high</h2><div class="wk7">
    ${Dn.map((d, i) => {
      const p = (D.plainWeek || []).find(x => x.iso === d.iso) || {};
      const th = D.thermal ? forDay(D.thermal.days, d) : null;
      const nm = th && has(th.depMax) ? th.tmax - th.depMax : null;
      return `<button type="button" class="wkr" data-day="${i}" aria-pressed="${i === S.day}">
        <span class="dn">${esc(d.dow)} ${esc(d.date)}</span>
        <span class="rng"><span>${deg(d.min && d.min[0])}</span>
          <span class="trk">${d.min && d.max ? `<i style="left:${pc(d.min[0])}%;right:${(100 - pc(d.max[0])).toFixed(1)}%"></i>` : ''}
          ${has(nm) ? `<u style="left:${pc(nm)}%"></u>` : ''}</span><span>${deg(d.max && d.max[0])}</span></span>
        <span class="wt">${(dayPct(i) || 0) >= 20 ? esc(p.headline || '') + ' ' : ''}${dayStats(d, i)}</span></button>`; }).join('')}</div>
    <p class="note">ECMWF's highs and lows. The upright mark is the normal high for the date.</p>
    ${more('Advice and confidence, day by day', (D.plainWeek || []).map(p =>
      `<p><b>${esc(p.day)}.</b> ${esc([p.detail, p.advice, p.confidence].filter(Boolean).join(' '))}</p>`).join(''))}</div>
    ${D.weekend && wk.length ? `<div class="card"><h2>The weekend: ${esc((D.weekend.verdict || '').replace(/\.$/, '').toLowerCase())}</h2>
      <p>${esc(weekendPlans(wk))}</p><div class="kpis" style="margin-top:12px">${wk.map(p => {
        const d = Dn.find(x => x.iso === p.iso) || {};
        return kpi(deg(d.max && d.max[0]) + ' / ' + deg(d.min && d.min[0]), `<b class="w" style="font-family:var(--font-ui)">${esc(d.long || p.day)}</b>${dayStats(d, Dn.indexOf(d))}`); }).join('')}</div></div>` : ''}`;
}

/* How far the week is from IMD's heatwave and cold-wave tests. Both tests
   must be met on one day, so both are shown for the day that comes closest. */
function criteriaHtml(){
  const T = D.thermal;
  if (!T || !T.limits || !T.days.length) return '';
  const L = T.limits, days = T.days.filter(d => has(d.tmax) && has(d.tmin));
  if (!days.length) return '';
  const h = days.reduce((a, b) => b.tmax > a.tmax ? b : a), c = days.reduce((a, b) => b.tmin < a.tmin ? b : a);
  const row = (name, d, ok1, t1, ok2, t2, flag) => `<div class="basin"><h3 style="margin:0 0 8px">${name}: ${esc(d.day)}</h3>
    <p>${pill(ok1 ? 's-serious' : 's-good', ok1 ? 'met' : 'not met')} ${t1}</p>
    <p style="margin-top:6px">${pill(ok2 ? 's-serious' : 's-good', ok2 ? 'met' : 'not met')} ${t2}</p>
    ${flag ? `<p class="warn" style="background:var(--surface-1)"><b>Both tests met.</b> IMD also needs two stations on two days running before it declares.</p>` : ''}</div>`;
  // 4.48 must not print as the 4.5 it just failed to reach.
  const s = (v, lim) => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(v.toFixed(1) === lim.toFixed(1) ? 2 : 1) + '°';
  return `<div class="card"><h2>Distance from a heatwave or a cold wave</h2><div class="bas">
    ${row('Hottest day', h, h.tmax >= L.heat, `${h.tmax.toFixed(1)}°, needs ${L.heat}°`,
      has(h.depMax) && h.depMax >= L.heatDep, has(h.depMax) ? `${s(h.depMax, L.heatDep)} from normal, needs +${L.heatDep}°` : 'no normal to compare with', h.heatFlag)}
    ${row('Coldest night', c, c.tmin <= L.cold, `${c.tmin.toFixed(1)}°, needs ${L.cold}° or lower`,
      has(c.depMin) && c.depMin <= L.coldDep, has(c.depMin) ? `${s(c.depMin, L.coldDep)} from normal, needs −${Math.abs(L.coldDep)}°` : 'no normal to compare with', c.coldFlag)}</div>
    <p class="note">IMD's tests for a ${esc(T.stationType)} station. An unofficial reading, never a warning.</p>
    ${more('Where the normals come from', `<p>${mdBold(T.caveat)}</p>`)}</div>`;
}

function fogHtml(){
  const F = D.fog || [];
  const lead = `<div class="card"><h2>Fog and mist at dawn</h2>`;
  if (!F.length) return lead + `<p>No morning this week looks like fog or mist to at least half the models.</p></div>`;
  const names = F[0].models.map(m => m.name);
  return lead + `<div class="scroll"><div class="hm" style="grid-template-columns:96px repeat(${names.length},minmax(92px,1fr))">
    <span class="h"></span>${names.map(n => `<span class="h">${esc(n)}</span>`).join('')}
    ${F.map(f => `<span class="h">${esc(f.day)}</span>` + names.map(n => {
      const m = f.models.find(x => x.name === n) || {level:'none'}, on = m.level !== 'none';
      return `<span class="c" style="min-height:52px;${on ? 'background:var(--accent);color:var(--on-accent)' : ''}">
        <span><b>${on ? esc(alertWord(m.level)) : 'Clear'}</b><br>${has(m.dep) ? m.dep.toFixed(1) + '° gap' : ''}</span></span>`;
    }).join('')).join('')}</div></div>
    <p class="note">The gap is how far the air is from saturation at dawn. Only GFS publishes visibility here, so fog
      is read from the ingredients. IMD's fog warnings are the official ones.</p>
    ${more('The reasoning, morning by morning', F.map(f => `<p><b>${esc(f.day)}.</b> ${mdBold(f.sentence)}</p>`).join(''))}</div>`;
}

function tempPanelHtml(){
  const T = D.thermal;
  const table = T && T.days.length ? `<div class="scroll"><table><thead><tr><th>Day</th><th class="num">High</th>
    <th class="num">vs normal</th><th class="num">Low</th><th class="num">vs normal</th><th class="num">Feels like</th></tr></thead><tbody>
    ${T.days.map(d => { const s = v => has(v) ? (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(1) : '–'; return `<tr><td>${esc(d.day)}</td>
      <td class="num">${deg(d.tmax)}</td><td class="num">${s(d.depMax)}</td><td class="num">${deg(d.tmin)}</td>
      <td class="num">${s(d.depMin)}</td><td class="num">${deg(d.heatIndex)}</td></tr>`; }).join('')}</tbody></table></div>` : '';
  return criteriaHtml() + (rainMode() && !D.coldest ? '' : coldestHtml()) + (rainMode() && !(D.fog || []).length ? '' : fogHtml())
    + (table ? `<div class="card"><h2>High, low and feels like</h2>${table}</div>` : '');
}

/* ---------- rain and radar ---------- */
function rainPanelHtml(){
  let h = '';
  const nc = D.nowcast || {};
  if (rainyWeek()){
    const R = D.rainSource, c = D.confidence;
    if (R && R.headline){
      const tw = R.thunder === 'likely' ? 'Thunderstorms likely' : R.thunder === 'possible' ? 'Thunderstorms possible' : '';
      h += `<div class="card"><h2>What kind of rain</h2><div class="srcline"><span class="srctag">${esc(R.label)}</span>
        ${tw ? `<span class="srctag src-thunder">${tw}</span>` : ''}
        ${has(R.windFrom) ? `<span class="srcwind">850 hPa wind from ${R.windFrom}° at ${R.windMs} m/s</span>` : ''}</div>
        <p class="rhead" style="margin-top:10px"><b>${esc(R.headline)}.</b></p>
        ${more('Why, and where it lands', mdBold(R.detail).split(/\n\n+/).map(p => `<p>${p}</p>`).join('')
          + (R.terrain ? `<p>${mdBold(R.terrain)}</p>` : '')
          + (tw && has(R.burst) && R.burst >= 0.28 ? `<p>About <b>${Math.round(R.burst * 100)}%</b> of the day's rain falls in one hour in the model: a shower, not steady rain.</p>` : '')
          + ((R.contributors || []).length ? `<p>Also in play: ${R.contributors.map(mdBold).join('; ')}.</p>` : ''))}</div>`;
    }
    h += `<div class="g2"><div class="card"><h2>When today</h2>${hbars(D.windows.map(w => ({label:w.label,
        sub:`${String(w.start).padStart(2, '0')}–${String(w.end).padStart(2, '0')}`, v:w.mm, valLabel:w.mm.toFixed(1) + ' mm',
        tip:`${w.label}: ${w.mm.toFixed(1)} mm, peak ${w.peak.toFixed(1)} mm/h`})), {aria:'Rain by part of today'})}</div>
      <div class="card"><h2>Model against model</h2>${hbars(D.models.map((m, i) => ({label:m.name, v:m.mm,
        valLabel:m.mm.toFixed(1) + ' mm', fill:`var(--m${{ECMWF:1, GFS:2, ICON:3}[m.name] || i + 1})`,
        tip:`${m.name}: ${m.mm.toFixed(1)} mm, ${m.band}`})), {aria:"Today's total by model"})}
        <p class="note">Never averaged: a mean is a number no model predicted.</p>
        ${D.spreadWarning ? `<div class="warn">${esc(D.spreadWarning)}</div>` : ''}</div></div>
      <div class="card"><h2>How sure this is</h2><div class="kpis">
        ${[['Whether it rains', c.occurrence, c.occurrenceRank], ['How much', c.amount, c.amountRank], ['What time', c.timing, c.timingRank]].map(x =>
          `<div class="kpi"><span>${x[0]}</span><b class="w">${esc(x[1])}</b>${meter(x[2])}</div>`).join('')}
        ${has(D.probHeavy) ? kpi(D.probHeavy + '%', `chance of heavy rain, ${D.heavyThreshold} mm or more`) : ''}</div>
        <p class="note">${esc(c.rationale)} Trust the category before the millimetres.</p></div>`;
    if (D.heatmap && D.heatmap.cells && D.heatmap.cells.flat().some(v => v > 0.05))
      h += `<div class="card"><h2>The week by time of day</h2>${heatmap(D.heatmap.days, D.heatmap.parts, D.heatmap.cells,
        {aria:'Rain by day and time of day'})}<p class="note">Millimetres. Empty cells are the dry windows.</p></div>`;
    if (D.gradient && D.gradient.length){
      const ramp = {coastal:'var(--seq-250)', transition:'var(--seq-400)', ghat:'var(--seq-650)', leeward:'var(--axis)'};
      h += `<div class="card"><h2>Coast to crest to rain shadow</h2>${hbars(D.gradient.map(s => ({label:s.name, sub:s.zone,
        v:s.hi, valLabel:`${s.lo.toFixed(0)}–${s.hi.toFixed(0)} mm`, fill:ramp[s.zone],
        tip:`${s.name}: 850 hPa ${s.wind}, terrain ${s.terrain}`})), {aria:'Rain across the terrain'})}
        ${D.gradientVerdict ? `<p class="note">${esc(D.gradientVerdict)}</p>` : ''}</div>`;
    }
    h += summaryHtml();
  }
  h += `<div class="card"><h2>Radar and the next few hours</h2>
    ${nc.verdict ? `<p class="rhead">${esc(nc.verdict)}</p>` : ''}
    ${(nc.hours || []).some(x => x.mm > 0) ? columns(nc.hours.map(x => ({v:x.mm, label:x.t.slice(0, 2),
      tip:`${x.t}: ${x.mm.toFixed(1)} mm/h`})), {aria:'Modelled rain over the next hours'}) : ''}
    ${radarExplainHtml(D)}
    ${nc.radar ? `<div class="radarbar"><span class="rdot" id="rdot"></span><span id="rstamp">Radar loading</span>
        <button class="sk-chip" type="button" id="rnow">Refresh now</button></div>
      <div class="radar" id="radarWrap">${nc.radar.slice(0, 2).map(r => `<figure>
        <img data-radar="${esc(r.url.split('?')[0])}" alt="${esc(r.name)}">
        <figcaption><b>${esc(r.name)}.</b> ${esc(r.why)}</figcaption></figure>`).join('')}</div>
      ${more('More radar pictures', nc.radar.slice(2).map(r => `<a class="lk" href="${esc(r.url)}" target="_blank" rel="noopener">
          <b>${esc(r.name)}</b><span>${esc(r.why)}</span></a>`).join('')
        + `<a class="lk" href="${esc(nc.radarPage)}" target="_blank" rel="noopener"><b>IMD radar page, animated</b><span>The sequence is what matters most.</span></a>
          <a class="lk" href="${esc(nc.rainviewer)}" target="_blank" rel="noopener"><b>RainViewer animation</b><span>About two hours of frames.</span></a>`)}
      ${more('The five-question scan' + (nc.scanAt ? `, answered at ${nc.scanAt}` : ''),
        (nc.scan && nc.scan.length ? `<ol class="qs">${nc.scan.map(x => `<li><b>${esc(x.q)}</b><div class="qaa">${mdBold(x.a)}</div></li>`).join('')}</ol>
          <p>Answered from the gridded analysis, not radar. It lags and smooths, so it misses a cell that has just fired.</p>`
          : `<ol class="qs">${(nc.questions || []).map(q => `<li>${esc(q)}</li>`).join('')}</ol>`))}
      ${more('What radar will not tell you', `<p>${(nc.limits || []).map(esc).join(' ')}</p>
        <p>One frame gives position, not motion, so nothing here is projected forward from it. Use IMD's own nowcasts
        for anything safety-critical.</p>`)}` : ''}</div>`;
  return h;
}

/* ---------- the working behind it ---------- */
function whyPanelHtml(){
  const g = D.ingredients || {}, M = D.monsoonState, s = D.summary;
  return `<div class="card"><h2>The ingredients today</h2><div class="kpis">
      ${kpi(nn(g.dewPoint) + '°', `dew point, ${nn(g.spread)}° below the air`)}
      ${kpi(nn(g.pwat) + ' mm', 'water in the whole column')}
      ${kpi(`${nn(g.rh925)}/${nn(g.rh850)}/${nn(g.rh700)}`, `humidity % at 925, 850, 700 hPa: ${esc(g.depthClass)}`, true)}
      ${kpi(nn(g.wind850Speed) + ' m/s', `850 hPa wind, from the ${esc(g.wind850Dir)}`)}
      ${kpi(nn(g.orographic) + ' m/s', `straight at the Ghats: ${esc(g.forcingClass)}`)}
      ${kpi(nn(g.capePeak), `CAPE, J/kg: ${esc(g.capeClass)}`)}
      ${kpi(nn(g.shear) + ' m/s', `shear: ${esc(g.shearClass)}`)}</div>
      <p><b>${esc(alertWord(D.regime))}.</b> ${esc(D.regimeNote)}</p>
      ${more('Mechanism and moisture notes', `<p>${esc(D.mechanism)}</p><p>${esc(g.moistureNote)} ${esc(g.liftNote)} ${esc(g.stormMode)}</p>`)}
      ${s && s.meteorology ? more('Why the weather is doing this', s.meteorology.map(t => `<p>${mdBold(t)}</p>`).join('')) : ''}
      ${s && s.geography ? more('Why the region splits the way it does', s.geography.map(t => `<p>${mdBold(t)}</p>`).join('')) : ''}
      ${D.synoptic ? more('The synoptic setting', `<div class="syn">${D.synoptic}</div>`) : ''}</div>
    ${M && M.sentence ? `<div class="card"><h2>Where the monsoon is</h2><p class="rhead"><b>${esc(M.label)}.</b> ${esc(M.sentence)}</p>
      ${M.disagrees ? `<div class="warn">The calendar says <b>${esc(M.calendar)}</b>; the fields say <b>${esc(M.diagnosed)}</b>, and this page follows the fields.</div>` : ''}
      ${(M.criteria || []).length ? `<div class="scroll"><table><thead><tr><th>IMD withdrawal test</th><th>Reads as</th><th>Evidence</th></tr></thead><tbody>
        ${M.criteria.map(c => `<tr><td>${esc(c.name)}</td><td>${pill(c.ok ? 's-warning' : 's-good', c.ok ? 'met' : 'not met')}</td><td>${esc(c.why)}</td></tr>`).join('')}
        </tbody></table></div>` : ''}<p class="note">${esc(M.note)}</p></div>` : ''}
    ${upstreamHtml()}${driversHtml()}${windyMapHtml()}${linksHtml()}`;
}

function render(){
  applyMood();
  if (D.page === 'weekly') return renderWeekly();
  S.day = startDay();
  document.getElementById('app').innerHTML =
    topHtml(D.site + (rainMode() ? ' rain' : ' weather'), 'today', '') + `<main class="in">
    ${D.nowLine ? `<div class="strip"><span class="live"></span><p>${mdBold(D.nowLine.replace(/\p{Extended_Pictographic}\uFE0F?/gu, '').trim())}</p></div>` : ''}
    ${alertsHtml()}
    ${dashDays().length ? `<div class="stats" id="stats" role="group" aria-label="Choose what the chart shows"></div>
    <section class="card" aria-labelledby="ctitle"><div class="chead"><h2 id="ctitle"></h2><div class="seg" id="seg"></div></div>
      <div class="read" id="read" aria-live="polite"></div><div id="plot"></div><p class="note" id="cnote"></p></section>` : ''}
    <div class="ptabs" id="ptabs" role="tablist" aria-label="Sections"></div>
    <section id="panel" role="tabpanel"></section>
    ${skodaHtml()}${refreshBarHtml()}${FOOT}</main>`;
  drawNow(); drawDays();
  if (dashDays().length){ drawStats(); drawSeg(); drawChart(); }
  drawPanel(dayPanels(), S);
  bindAll();
  skodaGreet();
}

/* ==========================================================================
   The MMR page: every place, every day, on a map and in a ranking
   ========================================================================== */
const FOGR = {none:0, haze:1, mist:2, fog:3, dense:4};
const FOGW = ['Clear', 'Haze', 'Mist', 'Fog', 'Dense fog'];
const PM = {
  low: {l:'Coldest night', u:'°', dp:1, dir:1, deep:'colder', head:'Night low'},
  high: {l:'Warmest day', u:'°', dp:1, dir:-1, deep:'hotter', head:'Day high'},
  feels: {l:'Feels hottest', u:'°', dp:0, dir:-1, deep:'hotter', head:'Feels like'},
  gust: {l:'Strongest gust', u:' kmph', dp:0, dir:-1, deep:'windier', head:'Peak gust'},
  rain: {l:'Wettest place', u:' mm', dp:0, dir:-1, deep:'wetter', head:'Rain'},
  fog: {l:'Foggiest dawn', u:'', dp:0, dir:-1, deep:'foggier', head:'Dawn fog'},
};
const ZONES = {all:'All', coastal:'Coast', transition:'Inland belt', ghat:'Ghats', leeward:'Rain shadow'};

/* One place, one element, for the chosen day or the whole week. The week's
   figure is the day that wins it, except rain, which adds up. */
function placeStat(p, m, day){
  if (m === 'fog'){
    const v = (day < 0 ? p.days : [p.days[day]]).map(x => FOGR[x.fog] || 0);
    const top = Math.max(...v), n = v.filter(x => x > 0).length;
    return {v:top + n / 100, text:FOGW[top], when:day < 0 && n ? `${n} morning${n > 1 ? 's' : ''}` : ''};
  }
  const pick = (day < 0 ? p.days : [p.days[day]]).map((x, i) => ({s:x[m], i:day < 0 ? i : day})).filter(x => x.s);
  if (!pick.length) return null;
  const say = v => v.toFixed(PM[m].dp) + PM[m].u;
  if (m === 'rain' && day < 0){
    const v = pick.reduce((a, x) => a + x.s[0], 0);
    return {v, text:'~' + say(v), when:'over the week'};
  }
  const b = pick.reduce((a, x) => PM[m].dir * x.s[0] < PM[m].dir * a.s[0] ? x : a);
  const d = dashDays()[b.i];
  return {v:b.s[0], lo:b.s[1], hi:b.s[2], text:say(b.s[0]),
    when:(m === 'low' ? 'night into ' : '') + d.dow + ' ' + d.date};
}
function ranking(m, day){
  return places().map(p => ({p, s:placeStat(p, m, day)})).filter(x => x.s)
    .sort((a, b) => PM[m].dir * (a.s.v - b.s.v));
}

function weekTiles(){
  const T = ['low', 'high', 'feels', 'gust', 'fog', 'rain'].map(m => {
    const r = ranking(m, W.day), top = r[0];
    const none = !top || ((m === 'rain' && top.s.v < 0.5) || (m === 'fog' && top.s.v < 1));
    const series = dashDays().map((_, i) => { const q = ranking(m, i)[0]; return q ? Math.floor(q.s.v * 10) / 10 : null; });
    return {id:m, l:PM[m].l, word:m === 'fog' || !top,
      v:!top ? 'Over' : none ? (m === 'fog' ? 'No fog' : '0 mm') : top.s.text,
      n:!top ? 'that night has already passed' : none ? 'at any of the ' + r.length + ' places'
        : `<b>${esc(top.p.name)}</b><br>${esc(top.s.when)}`, s:series};
  });
  const d = dashDays()[Math.max(0, W.day)], A = D.aqi || [];
  const worst = A.length ? A.reduce((a, b) => airPlan(b).v > airPlan(a).v ? b : a) : null;
  const a = W.day < 0 ? worst : forDay(A, d), p = airPlan(a);
  const near = [].concat((D.systems && D.systems.list) || []).sort((x, y) => x.distanceKm - y.distanceKm)[0];
  const bas = (D.basins || []).filter(b => has(b.closestKm)).sort((x, y) => x.closestKm - y.closestKm)[0];
  T.push({id:'air', l:'Air quality', v:p ? p.v : '–', n:p ? pill(airTone(p.cat), p.cat) + (W.day < 0 ? `<br>worst on ${esc(a.day)}` : '') : 'no reading',
    s:dashDays().map(x => { const q = airPlan(forDay(A, x)); return q ? q.v : null; }), open:true});
  T.push({id:'storm', l:'Nearest low', v:near ? near.distanceKm.toLocaleString() + ' km' : bas ? bas.closestKm.toLocaleString() + ' km' : 'None',
    word:!near && !bas, n:near ? esc(near.headline.split(' — ')[0].split(' - ')[0]) : bas ? esc(bas.basin) : 'none within range this week', s:[], open:true});
  return T;
}

function drawWeekHead(){
  const d = dashDays()[W.day];
  document.getElementById('days').innerHTML =
    `<button type="button" data-day="-1" aria-pressed="${W.day < 0}"><span class="d">Week</span><span class="dt">all seven</span></button>` +
    dashDays().map((x, i) => {
      const hi = ranking('high', i)[0], lo = ranking('low', i)[0], r = ranking('rain', i)[0];
      return `<button type="button" data-day="${i}" aria-pressed="${i === W.day}">
        <span class="d">${x.iso === istToday() ? 'Today' : esc(x.dow)}</span><span class="dt">${esc(x.date)}</span>
        <span class="hl">${deg(hi && hi.s.v)} <i>${deg(lo && lo.s.v)}</i></span>
        <span class="tg">${r && r.s.v >= 2.5 ? 'to ' + Math.round(r.s.v) + ' mm' : D.pageMode === 'rain' ? 'little rain' : 'dry'}</span></button>`;
    }).join('');
  const lo = ranking('low', W.day)[0], hi = ranking('high', W.day)[0], rn = ranking('rain', W.day)[0];
  const wet = D.pageMode === 'rain' && rn;
  const label = String(D.weekRegime.label).split(' · ').map(alertWord).join(', ');
  document.getElementById('now').innerHTML = `<div class="big">
      ${wet ? `<span>${Math.round(rn.s.v)}<small>mm at ${esc(rn.p.name)}</small></span>` : `<span>${deg(hi && hi.s.v)}<small>warmest, ${hi ? esc(hi.p.name) : ''}</small></span>`}
      <span>${wet ? deg(hi && hi.s.v) : deg(lo && lo.s.v)}<small>${wet ? 'warmest' : lo ? 'coldest, ' + esc(lo.p.name) : 'night has passed'}</small></span></div>
    <div class="say"><p class="dayname">${d ? esc((d.iso === istToday() ? 'Today, ' : '') + d.long) : esc(label)}</p>
      <p class="verdict">${W.day < 0 ? esc(D.weekRegime.note)
        : esc(((D.rainTypes || []).find(x => x.day === dayLab(d)) || {}).headline || '')}</p></div>`;
}

function drawWeek(){
  drawWeekHead(); buildSky();
  const T = weekTiles();
  document.getElementById('stats').innerHTML = T.map(t =>
    `<button type="button" class="st" data-tile="${t.id}"${t.open ? '' : ` aria-pressed="${t.id === W.tile}"`}>
      <span class="l">${t.l}</span><span class="v${t.word ? ' w' : ''}">${t.v}</span>
      <span class="n">${t.n}</span>${spark(t.s, W.day)}</button>`).join('');
  drawMap();
  if (W.panel === 'air') drawPanel(weekPanels(), W);
}

/* Places at their true positions. The coast and the crest of the Ghats are
   drawn by hand to orient the eye, and the page says so. */
const COAST = [[72.66,20],[72.72,19.85],[72.7,19.7],[72.74,19.55],[72.76,19.45],[72.8,19.33],[72.78,19.24],[72.82,19.12],
  [72.812,19.03],[72.802,18.9],[72.84,18.92],[72.87,19],[72.95,19.05],[72.97,18.95],[72.93,18.85],[72.87,18.75],[72.858,18.64],[72.9,18.45],[72.96,18.2]];
const CREST = [[73.52,20],[73.52,19.7],[73.66,19.5],[73.74,19.33],[73.55,19.08],[73.42,18.8],[73.38,18.55],[73.42,18.2]];
function drawMap(){
  const box = document.getElementById('map');
  if (!box) return;
  const m = W.tile, c = PM[m], all = ranking(m, W.day);
  const d = dashDays()[W.day];
  document.getElementById('mtitle').textContent = c.head + (d ? ', ' + d.dow + ' ' + d.date : ', whole week');
  document.getElementById('zones').innerHTML = Object.entries(ZONES).filter(z => z[0] === 'all' || places().some(p => p.zone === z[0]))
    .map(z => `<button type="button" data-zone="${z[0]}" aria-pressed="${W.zone === z[0]}">${z[1]}</button>`).join('');
  const rows = all.filter(x => W.zone === 'all' || x.p.zone === W.zone);
  if (!rows.length){
    box.innerHTML = ''; document.getElementById('rank').innerHTML = '<p>That night has already passed.</p>'; return;
  }
  const vals = all.map(x => x.s.v), lo = Math.min(...vals), hi = Math.max(...vals);
  const W0 = Math.max(260, box.clientWidth), H0 = Math.round(W0 * 1.04);
  const X = lon => (lon - 72.5) / 1.5 * W0, Y = lat => (19.86 - lat) / 1.5 * H0;
  const line = pts => pts.map(q => X(q[0]).toFixed(1) + ' ' + Y(q[1]).toFixed(1)).join('L');
  const shade = v => { const t = hi === lo ? 0.5 : (v - lo) / (hi - lo); return Math.round(12 + (c.dir > 0 ? 1 - t : t) * 88); };
  const sel = W.place && all.find(x => x.p.key === W.place);
  // Name only what the reader needs named: the leader, home, and a chosen place.
  const named = [sel || rows[0], all.find(x => x.p.home)].filter((x, i, a) => x && a.indexOf(x) === i);
  box.innerHTML = `<svg viewBox="0 0 ${W0} ${H0}" height="${H0}" role="img" aria-label="Map of ${all.length} places, shaded by ${esc(c.head.toLowerCase())}. The ranking beside it lists the same values.">
    <path d="M0 0L${line(COAST)}L0 ${H0}Z" fill="var(--sea)"/>
    <path d="M${line(CREST)}" fill="none" stroke="var(--axis)" stroke-width="3" stroke-dasharray="1 7" stroke-linecap="round"/>
    <text class="tick" x="${W0 * 0.03}" y="${H0 * 0.95}">Arabian Sea</text>
    <text class="tick" x="${X(73.44)}" y="${H0 * 0.96}">Ghats</text>
    ${all.slice().reverse().map(x => { const on = W.zone === 'all' || x.p.zone === W.zone; return `<circle data-place="${x.p.key}"
      cx="${X(x.p.lon)}" cy="${Y(x.p.lat)}" r="${sel === x ? 12 : 9}" opacity="${on ? 1 : 0.25}"
      fill="color-mix(in oklab,var(--accent) ${shade(x.s.v)}%,var(--surface-1))" stroke="var(--text-primary)"
      stroke-width="${x.p.home || sel === x ? 3 : 1.2}" data-tip="${esc(x.p.name)}: ${esc(x.s.text)}"/>`; }).join('')}
    ${named.map((x, i) => { const px = X(x.p.lon), end = px > W0 * 0.62; const up = i && Math.abs(Y(x.p.lat) - Y(named[0].p.lat)) < 18 ? 20 : 0;
      return `<text class="mlab" x="${px + (end ? -15 : 15)}" y="${Y(x.p.lat) + 5 + up}" text-anchor="${end ? 'end' : 'start'}">${esc(x.p.name)} ${esc(x.s.text)}</text>`; }).join('')}</svg>`;
  const los = all.map(x => has(x.s.lo) ? x.s.lo : x.s.v), his = all.map(x => has(x.s.hi) ? x.s.hi : x.s.v);
  const a = m === 'rain' || m === 'gust' || m === 'fog' ? 0 : Math.min(...los), z = Math.max(...his);
  const pc = v => (z === a ? 0 : (v - a) / (z - a) * 96 + 2).toFixed(1);
  document.getElementById('rank').innerHTML = `<div class="rk">${rows.map((x, i) => `<button type="button" data-place="${x.p.key}"
      aria-pressed="${sel === x}"><span class="i">${i + 1}</span>
    <span>${esc(x.p.name)}${x.p.home ? ' <b>(home)</b>' : ''}</span>
    <span class="pl">${has(x.s.lo) ? `<i style="left:${pc(x.s.lo)}%;right:${(100 - pc(x.s.hi)).toFixed(1)}%"></i>` : ''}<u style="left:${pc(x.s.v)}%"></u></span>
    <span class="q">${esc(x.s.text)}</span></button>`).join('')}</div>`;
  document.getElementById('mread').innerHTML = sel
    ? `<b>${esc(sel.p.name)}</b>${sel.p.elev >= 150 ? `, ${sel.p.elev} m up` : ''}: ` + ['low', 'high', 'feels', 'gust', 'rain', 'fog']
        .map(k => { const s = placeStat(sel.p, k, W.day); return s ? `${PM[k].head.toLowerCase()} <b>${esc(s.text)}</b>` : ''; }).filter(Boolean).join(', ') + '.'
    : `Deeper is ${c.deep}. Press a place to see everything about it.${m === 'rain' && W.day < 0
        ? " The week adds up ECMWF's daily totals: a size, not a figure." : ''}`;
}

function weekPanels(){
  const rainWk = (D.siteRows || []).some(s => (s.week || 0) >= 2.5), rm = D.pageMode === 'rain';
  const L = [];
  if (rm || rainWk) L.push(['rain', 'Rain by area', weekRainHtml]);
  L.push(['storm', 'Storms', () => basinsHtml() + systemsHtml()]);
  if (D.regions && D.regions.list && D.regions.list.length) L.push(['region', 'Maharashtra', regionsHtml]);
  L.push(['air', 'Air', airHtml]);
  if (rm) L.push(['wind', 'Wind and trough', forcingHtml]);
  L.push(['days', 'Day by day', () => `<div class="card"><h2>Day by day</h2>${(D.narratives || []).map((n, i) =>
    `<details class="more"${i ? '' : ' open'}><summary>${esc(n.day)}: ${esc(alertWord(n.regime))}</summary><div>${esc(n.text)}</div></details>`).join('')}</div>`]);
  L.push(['why', 'Behind the forecast', () => {
    const s = D.summary;
    return `<div class="card"><h2>The pattern this week</h2><p>${esc(D.weekRegime.note)}</p>
      <p class="note">Read from the wind: the 850 hPa flow at the Ghats, the monsoon trough and the offshore trough. Not from a rain total.</p>
      ${s && s.meteorology ? more('Why the weather is doing this', s.meteorology.map(t => `<p>${mdBold(t)}</p>`).join('')) : ''}
      ${D.synoptic ? more('The synoptic setting', `<div class="syn">${D.synoptic}</div>`) : ''}</div>
      ${upstreamHtml()}${driversHtml()}${windyMapHtml()}${linksHtml()}`; }]);
  return L;
}

function weekRainHtml(){
  const A = D.areas || [], S0 = D.siteRows || [];
  const cells = S0.map(s => s.cells.map(c => c.hi));
  const max = Math.max(...cells.flat(), 1);
  return `<div class="card"><h2>Rain by area, wettest first</h2>${hbars(A.map(a => ({label:a.name + (a.home ? ' (home)' : ''),
      v:a.weekMm, valLabel:'~' + a.weekMm.toFixed(0) + ' mm', fill:a.home ? 'var(--accent)' : 'var(--seq-400)',
      tip:`${a.name}: wettest ${a.wettestDay}, ${a.wettestMm.toFixed(0)} mm`})), {aria:'Weekly rain by area'})}
      <p class="note">The middle of the three models each day, averaged over each area and added up, so it will not
        match ECMWF's own totals on the map.</p>
      ${more('What to expect in each area', A.map(a => `<p><b>${esc(a.name)}.</b> ${esc(a.plain)}</p>`).join(''))}</div>
    <div class="card"><h2>Every place, every day</h2><div class="scroll"><div class="hm"
      style="grid-template-columns:120px repeat(${S0[0].cells.length},minmax(58px,1fr)) 64px">
      <span class="h"></span>${S0[0].cells.map(c => `<span class="h">${esc(c.short)}</span>`).join('')}<span class="h">Week</span>
      ${S0.map(s => `<span class="h">${esc(s.name.replace(/^(Navi )?Mumbai - /, ''))}</span>` + s.cells.map(c => {
        const t = c.hi / max; return `<span class="c" data-tip="${esc(c.tip)}" style="background:${c.hi < 1 ? 'none'
          : `color-mix(in oklab,var(--accent) ${Math.round(14 + t * 86)}%,var(--surface-1))`}${t > 0.55 ? ';color:var(--on-accent)' : ''}">${
          c.hi < 1 ? '–' : c.lo.toFixed(0) + '–' + c.hi.toFixed(0)}</span>`; }).join('') + `<span class="h"><b>~${s.week.toFixed(0)}</b></span>`).join('')}
      </div></div><p class="note">Millimetres in 24 hours, as the range across ECMWF, GFS and ICON. The week column adds up
      daily medians, so it gives a size and not a figure. A big gap between the Ghats and Pune means a classic westerly;
      a small one means an inland system and rain for everyone.</p></div>`;
}

function forcingHtml(){
  const T = D.thresholds;
  return `<div class="card"><h2>Wind straight at the Ghats</h2>${columns(D.windRows.map(r => ({v:Math.max(0, r.orographic), label:r.short,
      fill:r.orographic >= T.orogStrong ? 'var(--seq-650)' : r.orographic >= T.orogModerate ? 'var(--seq-550)' : 'var(--seq-250)',
      tip:`${r.day}: 850 hPa ${r.dir} ${r.speed.toFixed(1)} m/s, ${r.forcing}`})), {max:T.orogVeryStrong * 1.15, aria:'Terrain-normal wind by day'})}
      <p class="note">Metres per second. ${T.orogModerate.toFixed(1)} is a loaded engine, ${T.orogStrong.toFixed(1)} is strong. Wind running along
      the ridge lifts almost nothing however fast it is.</p></div>
    <div class="card"><h2>The monsoon trough</h2><div class="scroll"><table><thead><tr><th>Day</th><th class="num">Axis</th><th>Phase</th></tr></thead><tbody>
      ${(D.troughRows || []).map(r => `<tr><td>${esc(r.day)}</td><td class="num">${esc(r.axis)}</td>
        <td>${pill(r.phase.indexOf('break') === 0 ? 's-warning' : r.phase.indexOf('active') === 0 ? 's-good' : 's-none', r.phase)}</td></tr>`).join('')}
      </tbody></table></div><p class="note">Several days at the foothills, 28°N or beyond, is the break signal. Watch which way it moves across the week.</p></div>`;
}

function renderWeekly(){
  W.day = -1;
  if (D.pageMode === 'rain' && !W.place) W.tile = 'rain';
  document.getElementById('app').innerHTML = topHtml('Mumbai MMR week', 'week', ' wk') + `<main class="in">
    ${alertsHtml()}
    ${places().length ? `<div class="stats" id="stats" role="group" aria-label="Choose what the map shows"></div>
    <section class="card" aria-labelledby="mtitle"><div class="chead"><h2 id="mtitle"></h2>
      <div class="seg" id="zones" role="group" aria-label="Filter by zone" style="flex-wrap:wrap"></div></div>
      <p class="rhead" id="mread" aria-live="polite"></p>
      <div class="mapwrap"><div id="map"></div><div id="rank"></div></div>
      <p class="note">Dots mark ECMWF's value and the bar behind each one spans all three models. Coast and crest are drawn by hand.
        A 25 km grid blurs neighbouring towns together, so a gap of a few tenths between two of them means nothing.</p></section>` : ''}
    <div class="ptabs" id="ptabs" role="tablist" aria-label="Sections"></div>
    <section id="panel" role="tabpanel"></section>
    ${skodaHtml()}${FOOT}</main>`;
  if (places().length) drawWeek();
  else document.getElementById('now').innerHTML = `<div class="say"><p class="dayname">${esc(D.weekRegime.label)}</p><p class="verdict">${esc(D.weekRegime.note)}</p></div>`;
  drawPanel(weekPanels(), W);
  bindAll();
  skodaGreet();
}

/* ---------- live radar ------------------------------------------------
   IMD overwrites these images in place roughly every 10 minutes, always at the
   same URL. A page built once therefore shows whatever frame existed at build
   time unless the browser is told to re-fetch, which is what the cache-busting
   timestamp does here.

   The published artifact runs under a CSP that blocks requests to external
   hosts, so these images cannot load there at all. Rather than leave two
   broken image boxes, the failure is detected and replaced with links that do
   work. */
const RADAR_MS = 5 * 60 * 1000;
let radarTimer = null, radarFailed = false;

function radarRefresh(manual){
  const imgs = document.querySelectorAll('#radarWrap img[data-radar]');
  if (!imgs.length) return;
  const stamp = document.getElementById('rstamp');
  const dot = document.getElementById('rdot');
  const t = Date.now();
  let pending = imgs.length, failed = 0;

  imgs.forEach(img => {
    const base = img.dataset.radar;
    const probe = new Image();
    probe.onload = () => {
      img.src = probe.src;
      if (--pending === 0) settle();
    };
    probe.onerror = () => { failed++; if (--pending === 0) settle(); };
    probe.src = base + '?t=' + t;
  });

  function settle(){
    if (failed === imgs.length){
      radarFailed = true;
      if (dot) dot.className = 'rdot dead';
      if (stamp) stamp.textContent = 'Radar images blocked here';
      showRadarFallback();
      clearInterval(radarTimer);
      return;
    }
    if (dot) dot.className = 'rdot live';
    if (stamp){
      stamp.textContent = 'Radar updated ' +
        new Date().toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}) +
        ' · auto-refreshes every 5 min';
    }
  }
}

function showRadarFallback(){
  const wrap = document.getElementById('radarWrap');
  if (!wrap || wrap.dataset.fallback) return;
  wrap.dataset.fallback = '1';
  const nc = (DAILY && DAILY.nowcast) || {};
  wrap.innerHTML = `<div class="radar-fallback">
    <b>Live radar can't display on this shared page.</b><br>
    It's hosted on claude.ai, which blocks images loaded from other sites —
    IMD's radar server is one of those. The links still work:
    <div style="margin-top:10px">
      ${(nc.radar || []).map(r => `<a class="lk" href="${esc(r.url)}" target="_blank" rel="noopener"><b>${esc(r.name)}</b></a>`).join('')}
      ${nc.radarPage ? `<a class="lk" href="${esc(nc.radarPage)}" target="_blank" rel="noopener"><b>IMD radar page (animated)</b></a>` : ''}
    </div>
    <div style="margin-top:10px"><b>Or open the public page instead</b> —
      the radar displays inline there and refreshes itself:<br>
      <a class="lk" href="https://${REPO.split('/')[0]}.github.io/${REPO.split('/')[1]}/"
         target="_blank" rel="noopener"><b>steve-csv.github.io/kalyan-weather</b></a>
    </div></div>`;
}

function startRadar(){
  if (!document.getElementById('radarWrap')) return;
  if (radarFailed) return showRadarFallback();
  radarRefresh(false);
  clearInterval(radarTimer);
  radarTimer = setInterval(() => { if (!radarFailed) radarRefresh(false); },
                           RADAR_MS);
  const btn = document.getElementById('rnow');
  if (btn && !btn.dataset.bound){
    btn.dataset.bound = '1';
    btn.addEventListener('click', () => radarRefresh(true));
  }
}

function bindAll(){
  wire();
  buildSky();
  skodaBind();
  const theme = document.getElementById('themeBtn');
  if (theme && !theme.dataset.bound){
    theme.dataset.bound = '1';
    theme.addEventListener('click', toggleTheme);
  }
  const tabs = document.getElementById('viewTabs');
  if (tabs && !tabs.dataset.bound){
    tabs.dataset.bound = '1';
    tabs.addEventListener('click', (ev) => {
      const btn = ev.target.closest('button[data-view]');
      if (btn) showView(btn.dataset.view);
    });
  }
  const rbtn = document.getElementById('rbtn');
  if (rbtn && !rbtn.dataset.bound){
    rbtn.dataset.bound = '1';
    rbtn.addEventListener('click', doRefresh);
  }
}

function skodaGreet(){
  const log = document.getElementById('skLog');
  if (!log || log.childElementCount) return;
  if (SK_LOG){                        // back from the other tab
    log.innerHTML = SK_LOG;
    log.scrollTop = log.scrollHeight;
    return;
  }
  const days = (DAILY && DAILY.plainWeek) || (WEEKLY && WEEKLY.plainWeek) || [];
  const hour = new Date().getHours();
  const greet = hour < 12 ? "Morning" : hour < 17 ? "Afternoon" : "Evening";
  let opener = `${greet}! I'm Sam. Ask me anything about the weather here.`;
  if (days.length){
    const wet = days.filter(d => !/^(dry|mostly dry)/i.test(d.headline || '')).length;
    const R = (DAILY && DAILY.radarNow) || null;
    opener = `${greet}! I'm Sam. I've got the radar`
           + (R && R.at ? ` (last scan ${R.at})` : '')
           + ` and the next ${days.length} days in front of me`
           + (wet ? ` — ${wet} of them with rain in` : '')
           + ". Ask me whatever you like, in English, Hindi or Marathi.";
  }
  skPush(opener, 'a');
}

SamAI.start();
render();
</script>
</body>
</html>
"""
