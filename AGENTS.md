# Working on this repository

A rainfall forecasting agent for Kalyan West and the Mumbai Metropolitan
Region. `README.md` explains how to run it; `KNOWLEDGE.md` holds the
meteorological doctrine it reasons from. This file is for whoever — or
whatever — edits the code next.

## What this is, and what it is not

It runs **no weather model of its own**. Every number comes from ECMWF, GFS
and ICON via Open-Meteo, with ERA5 reanalysis as the verification truth. What
this repository contributes is the diagnostic layer on top: naming the
mechanism, applying terrain, splitting confidence, phrasing it for a
non-specialist, and scoring itself afterwards.

That framing matters when you change something. The value is not in producing
a number — anyone can read a number off Windy. It is in the number arriving
with an honest account of where it came from and how often it has been wrong.

## Ground rules

These are not style preferences. Each one exists because breaking it produced
a confidently wrong forecast at some point.

1. **Never average the models.** Report the spread. Three models disagreeing
   is information; their mean is a number no model predicted.
2. **Never invent precision.** If the underlying data cannot support a claim,
   do not make the claim more specific than the data. Two live examples are
   in "Traps" below.
3. **Never verify against a model's own analysis.** Truth is ERA5, pinned
   explicitly. Anything else is marking your own homework.
4. **Publish the misses.** The track record exists to be checkable. Do not add
   filtering that quietly improves it.
5. **State limits where the reader will see them**, not only in comments. The
   page carries its own caveats deliberately.
6. **One dependency, and no more without asking.** Standard library only,
   with a single exception: **Pillow**, used by `radar.py` to decode IMD's
   radar GIF. It was added on 12 Sep 2026 and it broke the earlier rule that
   this line stated — flagged at the time, not quietly rewritten. The cloud
   workflow has an install step for it; do not remove that step, because
   `radar.fetch()` degrades silently to "no radar section" when Pillow is
   missing. If the project should go back to zero dependencies, the path is a
   hand-written GIF/LZW decoder alongside `pngread.py`, not deleting Pillow.

## Layout

```
wxagent/
  config.py       sites, zones, thresholds. Zone drives RAINFALL role;
                  imd_type drives HEAT/COLD role. They differ on purpose.
  sources.py      all Open-Meteo access. Multi-site fetches are batched.
  diagnostics.py  moisture / lift / stability / organisation, burst risk
  systems.py      pressure field, low tracking, basins, offshore trough
  upstream.py     Somali jet, mid-level dry-air intrusion
  belts.py        named-belt rain arrivals in plain language
  nowcast.py      IMD radar products, the five-question scan
  radar.py        decodes both Mumbai radars to dBZ per ~1 km square;
                  radar_glyphs.py holds the digit templates that read the
                  C-band's printed scan time
  rainsource.py   what KIND of rain: monsoon, easterly, system, storms
  withdrawal.py   where the monsoon is - onset, break, withdrawal, and the
                  northeast monsoon - diagnosed, never read off the calendar
  fog.py          radiation fog, mist and haze, per model, never averaged
  wind.py         surface wind, the sea breeze, and feels-like
  aqi.py          air quality on CPCB's national scale, from Open-Meteo's
                  air-quality endpoint (CAMS) through sources._get_json
  regions.py      Maharashtra and neighbours, in forecasters' regions
  samkb.py        Sam's written notes, shipped into the page
  plain.py        the forecaster-register wording layer
  recent.py       rolling forecast-vs-actual record
  dashboard.py    the figures behind the page's tiles, day strip, hourly chart
                  and map: [primary, lowest model, highest model] per day,
                  one hourly series per model. Never a mean.
  backtest.py     deep multi-season scoring with bootstrap intervals
  web.py          the entire HTML/CSS/JS template
  ghpages.py      public build into docs/, secret guard, publish
docs/             GENERATED. Never hand-edit; gh-publish overwrites it.
forecasts/        GENERATED and gitignored. Working output.
.cache/           gitignored. Holds ERA5 normals — see Performance.
```

## Traps

Every one of these was a real defect that shipped or nearly shipped.

**Terrain sign is zone-dependent.** The terrain-normal component is
`speed × cos(dir − 260°)`, but the same westerly is *upslope* at Matheran and
*descending* at Pune. An unsigned value inverts the rain shadow and reports
Pune as the wettest place in the region. Use `orographic_reading(component,
zone)`, never the raw number.

**Basins follow the coastline, not a rectangle.** `lon > 80 and lat < 23`
calls Chhattisgarh the Bay of Bengal, and the page then announces a marine
system forming while the low sits over central India. `_basin()` interpolates
the real coast.

**ERA5 must be requested explicitly.** The archive default is "seamless": it
serves ERA5 where ERA5 exists and silently splices in ECMWF's own IFS
analysis for recent days. Verifying an ECMWF forecast against an ECMWF
analysis inflates the score exactly where a reader is most likely to look.
`fetch_truth` passes `models=era5`; keep it.

**ERA5 arrives in patches, not with a fixed lag.** On 27 Aug 2026 the archive
held 1–12 Aug and 21 Aug and nothing in between. Any fixed short window can
land inside a hole. `recent.py` scores over 35 days and lists 14.

**ERA5 is also revised, so a past season's score is not fixed.** Re-running the
deep backtest on 30 Sep 2026 changed seasons whose windows had not moved: 2025
gained two rain days, and both 2024 and 2025 lost dry-to-wet transitions, which
lifted persistence by 0.09–0.14 HSS with not one forecast changing — the same
order as the gap the report is trying to measure. 16% of days sit within a
millimetre of the 2.5 mm wet/dry line, so sub-millimetre revisions reclassify
them, and persistence lives or dies on exactly those transitions. The report
stamps the date the archive was read and says to compare rows only within one
run. Never quote a figure from an older copy against a newer one.

**`minutely_15` is not real here.** ECMWF has no native 15-minute output for
this location, so Open-Meteo spreads the hourly value across four steps —
measured at Lonavala, 12 of 13 hours had all four steps byte-identical. It
was used, then removed. Quoting an arrival time to the quarter-hour off that
is invented precision.

**A 25 km grid cannot place a convective cell.** 20 mm on one town in fifteen
minutes averages to drizzle across the box. When CAPE, low-level moisture,
dry mid-levels and upslope flow line up, `burst_risk()` says the hourly rates
will understate the experience. The models are not wrong about the total;
they are useless about the afternoon.

**Radar pixels ARE read now — and this entry used to say they could not be.**
It claimed IMD's GIF "publishes no georeferencing". It publishes it PRINTED IN
THE IMAGE, and the page told readers it was dry during rain for five days on
the strength of that mistake. `radar.py` now decodes both Mumbai radars; the
belts still carry the model field alongside, labelled as such. RainViewer is
still useless here: its tile CDN serves a static placeholder to this network,
identical bytes for every tile, timestamp and city.

**A radar's file time is not its scan time.** Both Mumbai radars upload 10–25
minutes after the scan, and the C-band file is re-uploaded byte-identical
every few minutes — so a radar that stalled hours ago looks live. The C-band's
printed stamp is read off the image (`radar_glyphs.py`); Colaba's is an upload
time and the page says "published", never "scanned".

**A suspended radar still answers 200 OK.** On 21 Nov 2026 both Colaba
products were a photograph of the radome captioned "DWR OBSERVATION
SUSPENDED", served at the usual URLs with a fresh Last-Modified. The run
called it "layout may have changed" and the page lost its second radar without
saying why. `radar.fetch()` now treats a frame too small to hold the colour
key as not-a-scan, and the lead radar's check note tells the reader.

**A night is not a date.** The coldest-places ranking first took each
calendar date's minimum, so a 13:18 build ranked that morning's cold, already
over, and labelled it "Sat 21 Nov", which a reader at lunchtime takes to mean
tonight. Nights run 18:00–09:00, are named by the dawn they end in, and are
dropped once that dawn has passed.

**One radar cannot referee another unless it is seeing.** Clutter is
site-specific, so the other radar is the natural check — but on 22 Sep 2026
Colaba showed one speck in 250 km while the C-band had an organised sea band,
and that evening it saw 31% of the C-band's echo. It may only confirm or doubt
a reading when it sees at least half as much echo and the scans are within 15
minutes.

**Name the driver only when there is rain to drive.** The rain-type branches
answer "what kind of rain" even on a dry day: on 27 Sep 2026 a low 546 km away
had the card describing widespread system rain on a 0.3 mm day with 22%
humidity at 3 km. `classify()` checks the day's total first.

**Two publishers race.** The laptop task and the GitHub Actions run both push
`docs/`. On a refused push, `publish()` moves to the remote tip and re-commits
rather than rebasing — replaying an identical build produces an empty
cherry-pick that halts git mid-rebase waiting for a `--skip` no unattended run
sends.

**The models have standing dawn-humidity biases, so "2 of 3 agree" can mean
one model decided it.** Over 2–9 Oct 2026 at Kalyan the dawn dew-point
depression averaged 1.2 °C in ICON (never above 1.6), 1.8 °C in ECMWF, and
4.5 °C in GFS (never below 2.4). ICON is a standing yes for fog, GFS a
standing no, so every call in that regime rested on ECMWF alone while the page
said two of three agreed. `fog.py` names the models instead of counting them.
The same spread is why only GFS publishes a visibility field here and why it
read 24 km on mornings the other two called fog — see the fog entries in
`samkb.py`.

**This was built in a monsoon, and it breaks when the season changes.** On
20 Nov 2026, the first winter it ran through, the daily build crashed: the
track-record summary formatted the average error on wet days unconditionally,
and a 35-day window with no wet days has none. The same run found the page
headed "rain forecast" over a 0% hero, the MMR week labelled "BREAK / SUBDUED
— the monsoon engine is idling", Bay of Bengal text about dragging "the
monsoon trough", a systems alert promising "widespread rain" in a week every
model called dry, and the northeast-monsoon state switched off because the
calendar said winter. None of it could show up between June and September.
Anything you change, run it against an out-of-season date before trusting it.
The page now has a weather mode (`pageMode`, from the diagnosed season) that
leads with temperature, air, cyclones and cold; keep both modes rendering.

**The air-quality model's ozone is its weakest number, and it decides the
index.** On the first run ozone drove CAMS's AQI on five of six days and put
Sunday at "very poor 304" while particulates said 192 — the inverse of a
Mumbai winter, where official stations usually name PM10 or PM2.5. PM10 also
came out nearly equal to PM2.5, which real road and building dust would not
allow. The full CPCB index is still shown, with its driver named; alerts and
health advice key on the particulate index (`AQIDay.pm_index`). Do not let an
ozone-only number raise an alert.

**Low model probability does not mean dry.** Measured over 2024–26: in the
0–20% band the ensemble averaged 4% and it rained on 24% of those days. All
the members share one blind spot for locally forced convection. The wording
layer says "nothing organised expected", never "dry", during the monsoon.

**A normals window that crosses New Year ran backwards.** The ±7-day window
was built from two dates in one year, so from 26 Dec to 7 Jan its end came
before its start, the archive refused, and every "vs normal" figure went blank
with nothing in the log. `thermal.fetch_normals` now asks once per site for ten
whole years, pinned to ERA5, and does the windowing itself. The old code also
averaged single dates while the page claimed a ±7-day window; figures moved by
up to about 1 °C when that was put right.

**`actions/cache` saves nothing when the job fails.** Nearly every cloud run in
December 2026 hit its step limit, apparently re-downloading normals each day
because the run that fetched them never lived to save them. The workflow now
restores and saves in separate steps, and the save runs even after a failure.

**An old picture under "right now".** With the C-band stalled for 21 hours the
text was correctly read from Colaba while the C-band's last frame sat beside
it. A frame over an hour old now goes behind its own label, with its age.

## The page

`web.py` holds one template for both pages. It is a dashboard: a banner with
the day picker, figures you can press, one chart (or the MMR map) that they
drive, then sections drawn on demand by `drawPanel`. Long prose belongs inside
`more(...)`; a limit the reader needs stays outside it.

**The season colours the page.** `season()` sets `data-season` on `<html>`:
`winter` sky blue, `monsoon` dark grey, `summer` yellow. It reads `seasonKey`,
which is diagnosed. In the pre- and post-monsoon months the day decides: wet is
grey, clear is yellow. Every colour is a token at the top of the stylesheet, so
a new season is one block there. The site opens in its daylight colours
whatever the device prefers; the button gives the night version.

The three model colours were checked for colour-blind separation and contrast
on every season's card colour, and each line also has its own dash. If you
change a card colour, check them again. Colour never carries meaning alone.

`dash` may be missing from an older cached payload. The page must still draw.

Test all three seasons before publishing, not just today's: change `seasonKey`
and `pageMode` in a payload and render it. Press every tile, day and section at
phone width. A script error inside a section leaves the previous one on screen,
which looks like a dead button, not a crash.

## Performance

`.cache/` holds ERA5 climate normals — ten years per site, from the slow
archive API, one request and one file per site per year of use. The workflow
caches the directory between runs.

Multi-site fetches are batched (`SITES_PER_REQUEST`). Nineteen sites in one
request set take about 6 seconds; one request per site took minutes.

## Checking your work

There is no test suite. Verification is by running it:

```bash
python -m py_compile wxagent/*.py
python -m wxagent daily --no-notify        # writes forecasts/ + index.html
python -m wxagent weekly                   # the MMR page
python -m wxagent render                   # rebuild pages from cache, no API
python -m wxagent backtest --deep --cached # re-score without refetching
```

`render` and `--cached` cost no API calls — use them while iterating on
wording or layout.

For page changes, open `forecasts/index.html` in a browser and check the
thing you changed actually rendered. Several bugs here looked correct in the
markup and wrong on screen: an SVG scaling animation whose cells sank through
the ground because `transform-origin` defaults to `0 0`, and labels that
rendered at an effective 4.6 px on a phone. Check both themes and a narrow
viewport.

## Publishing

`python -m wxagent gh-publish` builds the public copy into `docs/`, scans the
**staged content** for secrets, commits and pushes. GitHub Pages serves
`docs/` — allow a few minutes, plus CDN cache.

Never commit `wxagent/local_config.py` (API keys), `logs/`, `forecasts/` or
`.cache/`. The Windy map key is stripped from the public build; the free
Windy point API returns deliberately scrambled data and is never used as a
data source.
