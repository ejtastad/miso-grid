# MISO grid project

Energy-transition charts and a live MISO grid page.

## docs/index.html — live page for GitHub Pages (served from /docs)
- Single static file. In the visitor's browser it fetches MISO's public API
  (https://public-api.misoenergy.org/api/..., CORS allows any origin) every 5 minutes.
- Endpoints used: FuelMix/Today, WindSolar/GetCombined, RealTimeTotalLoad,
  MarketPricing/GetExAnteLmp, Snapshot.
- MISO timestamps are Eastern Standard Time all year (UTC-5); the page shows Central time.
- Self-hosts d3 7.9.0 (docs/vendor/, ISC license; the same bytes as cdnjs, SRI hash kept) and html-to-image 1.11.13 (MIT, loaded only for a long-press save) and Fira Sans
  400/500/700, latin subset (docs/fonts/, OFL). The only outside origin is MISO's API (preconnected).
- Performance (measured 2026-12-18 with headless Chrome, phone profile = 4x CPU, 9 Mbps):
  - Today's price line needs MISO's whole-day ex-post file (~9 MB gzipped, ~40 MB of JSON by evening).
    No smaller source exists: the API's only other ex-post feeds are Current (latest interval) and
    Previous (all of yesterday). So it is fetched only when the today line is shown (needsMec), after the
    fuel-mix chart is up (NOT with fetch priority 'low': Chrome then ran it 2-15x slower), and the parsed points are kept in localStorage (miso-grid:mec-today) so a reload within
    ~12 minutes needs only Current, and a later visit shows the line while it refreshes.
  - A small script in <head> starts the five live MISO requests (window.__misoEarly, used once by get())
    while d3 downloads, and the first load draws each part as its data arrives (MISO's feeds vary from
    0.5 s to 4 s), instead of waiting for all five.
  - Charts redraw only when the page WIDTH changes (ResizeObserver); the height-triggered cascade used to
    redraw everything 5x per load. Until the first load finishes, charts say "Loading…", not an error.
  - The plant map loads when it comes near the screen (IntersectionObserver); its height is reserved.
    The history loads right after the live data unless the page opens on another view. No drawing
    while the tab is hidden; a stale tab reloads when shown again.
- Partly reported 5-minute fuel-mix intervals (total < 60% of the day's median) are skipped.
- Demand "actual" = RealTimeTotalLoad.FiveMinTotalLoad (measured); forecast = MediumTermLoadForecast.
  ClearedMW is NOT actual demand.

- Power plant map section reads docs/data/miso_plants.json and docs/data/us-states.json
  (same folder, so it must be served over http, not opened as a file://).
  States are drawn through d3.geoTransform (planar) because the outline file's ring winding
  inverts them under d3's spherical geoPath.

- Generation chart has Today / Week / Month / Year buttons and a marginal energy cost (MEC) line on a
  right-hand $/MWh axis, drawn last with a panel-colored halo so it stays visible over the areas.
  MEC = LMP - MLC - MCC (identical at every node). Rare spikes are clamped at the chart edge and named
  in the note under the chart.
  - Today: MISO only serves today's 5-minute ex-post prices for all ~2,600 nodes at once
    (MarketPricing/GetRealTimeFiveMinExPost/Rolling, ~8 MB gzipped by evening), so the page streams it
    once and keeps only MINN.HUB, then appends from .../Current (~40 KB) every 5 minutes.
  - Week (hourly), Month and Year (daily averages) read docs/data/miso_history.json; clicking a day
    (mouse only, so touch can still read tooltips) opens it in the Day view.
  - Day: date picker for any day (hourly, docs/data/hourly/YYYY-MM.json, fetched per month); today shows
    the live 5-minute data. "Compare with" adds a second day: both stacked charts on shared GW and $
    scales, an hourly price overlay and a side-by-side table. With today, only the hours both days have
    are compared (today averaged into hours).
  - Month: "Past 30 days" or any calendar month (select, ‹ › step through it). "Compare with" puts the
    same month (or the same 30 dates) in an earlier year beside it: two stacked charts on shared scales,
    a daily price overlay lined up by day, and a side-by-side table (incl. total TWh). For the current,
    partial month only the days both have go in the table. Day and month comparisons share drawPair(),
    drawMecCompare() (hourSlots/daySlots) and cmpTable().
  - The address bar keeps the view: #day=YYYY-MM-DD&vs=YYYY-MM-DD, #month=YYYY-MM&vs=YYYY,
    #month&vs=YYYY (past 30 days), #week, #month, #year.

### Other grids (worker/, Cloudflare Worker "grid-proxy")
- Picker: live every 5 minutes = MISO, NYISO, ISO-NE, ERCOT, CAISO; hourly from EIA = PJM, SPP, Southeast,
  Carolinas, Florida, Tennessee Valley, Northwest, Southwest (GRIDS[id].eia). The address keeps grid + view:
  #grid=nyiso&month=2026-07&vs=2025 (MISO has no grid= part). MISO is still read straight from MISO's API; the
  other grids come from the proxy's /live/<grid> in one request. They hide the wind/solar forecast card and
  missing tiles (NYISO has no net-imports figure); EIA grids also hide the price tile, hub prices and the
  price line (GRIDS[id].nomarket = no wholesale market at all).
- EIA live data (Worker, eiaSource): api.eia.gov/v2/electricity/rto/{fuel-type-data,region-data} with the
  EIA_KEY Worker SECRET (set by the user with `wrangler secret put EIA_KEY`; never in the repo or page; never
  put the request URL in an error, it holds the key). Respondents are EIA region codes (CENT, MIDA, SE, CAR,
  FLA, TEN, NW, SW). api.eia.gov answers 403 to scripted requests from the user's Mac but works from
  Cloudflare. Runs every 15 minutes (cron 1-59/15, one KV write each: 96/day, total 960 of the 1,000 free).
- History for every grid but MISO: scripts/update_grid_history.py reads EIA's six-month EIA-930 BALANCE
  files (www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_YYYY_{Jan_Jun,Jul_Dec}.csv; no key,
  regenerated daily ~15:45 UTC, ~45 MB each; plain User-Agent) and writes the same shapes as MISO's:
  docs/data/<grid>_history.json and docs/data/hourly/<grid>/YYYY-MM.json. ISOs match on the Balancing
  Authority column, regions on the Region column; "(Adjusted)" net generation columns; hours where fewer
  authorities reported than that month's median are dropped; only full 24-hour days are kept. Days are the
  grid's local STANDARD time (GRIDS[id].std hours behind UTC, default 5; the page's estMs/marketDate use
  STD). Normal runs rewrite the last 45 days (keeping prices already filled); --all rebuilds from 2023.
  CAISO (BA CISO) reports its batteries to EIA as "Other Fuel Sources" (its Battery Storage column is empty; checked
  against CAISO's own outlook/history/YYYYMMDD/fuelsource.csv: 2026-12-14 hour by hour, 2025-08-20 and 2023-11-15 daily
  averages match; no biomass or geothermal in it; EIA has CISO geothermal only from 2025-12-16, before that none), so
  OTHER_IS_BATTERY maps that column to Battery; the Worker does the same for US48 and region CAL (cisoBattery: CISO's
  OTH moved to Battery). Every other authority reports batteries as Battery, but only from EIA's 2024 H2 files on;
  before that EIA had no battery columns, so other grids' batteries are in Other until mid-2024. Battery = net
  discharge per hour (charging is dropped, like every source's negatives).
- History prices (fill_prices, same script; ms 2 = all 24 hours, 1 = partial, retried 10 days): NYISO
  mis.nyiso.com/public/csv/rtlbmp/YYYYMM01rtlbmp_zone_csv.zip (hourly integrated RT, Eastern prevailing hour
  beginning, MEC = median over 11 zones of LBMP - losses + congestion); ISO-NE www.iso-ne.com/histRpts/rt-lmp/
  lmp_rt_final_YYYYMMDD.csv (2.4 MB/day; hub 4000 Energy Component; hour ending, "02X" = repeated hour; plain
  tool User-Agents get a redirect, so it sends a Mozilla-style one); CAISO OASIS PRC_INTVL_LMP RTM at
  TH_NP15_GEN-APND, MCE, 15 days per request, 6 s apart (429 otherwise). A standard-time day's last hour can
  be in the next day's file, so the next day is fetched too. Normal runs fetch at most 60 days per grid; the
  full backfill takes about an hour (CAISO). OASIS keeps only ~39 months, so CAISO prices start 2023-09-07
  (PRICE_KEPT_DAYS stops retries); NYISO's own July 2026 zip lacks 19 days, so those have no price. The page shows these via GRIDS[id].histPrices. ERCOT (archive
  needs an account), PJM (key) and SPP have no history prices.
  Workflow .github/workflows/update-grid-history.yml, daily 16:37 UTC, concurrency group data-commit.
- "All grids" (grid id `all`, top of the picker, #grid=all): the Lower 48. Live = EIA respondent US48 in the Worker's
  EIA group (eiaSource('US48'); it also returns `regions` = each of EIA's 13 regions' mix in the latest hour all
  have reported, EIA_REGIONS maps them to this site's grid ids). History = build_all() in update_grid_history.py:
  every balancing authority in the 13 regions summed per hour (Eastern standard days); a utility's missing hour is
  filled from the same hour on the nearest day it reported (up to FILL_DAYS = 7), longer gaps are left out (the
  raw per-region median-count rule dropped 80 days); the series stops at the last hour every region has. Files:
  docs/data/all_history.json (+ `regions` averages for week / 30 days / 365 days) and docs/data/hourly/all/
  YYYY-MM.json (+ `regions` = each region's daily average). The page's "Each region's generation" card
  (drawRegions) shows the period the main chart shows, GW or shares; clicking a region opens it (touch: its name).
  No prices for `all`. `--only all` rebuilds just this.
  Map for `all` (loadRegionMap/drawRegionMap, moved under the main chart): docs/data/regions.json = EIA-930
  balancing-authority areas from Esri's public "Balancing_Authorities_Summary" FeatureServer/31 (fields
  balancing_authority_code, eia_region; the old HIFLD Control Areas host is gone), built once with mapshaper:
  drop overlapping marketers/generation-only BAs (SEPA SPA GRID AVRN DEAA YAD GWA WWA HST DOPD CHPD GCPD),
  -clean overlap-rule=max-area, -dissolve eia_region, -clean gap-fill-area=40000km2, -clip us-states, -simplify 8%,
  -filter-islands min-area=300km2 (~42 KB). Shaded by wind + solar share for the charts' period (regLast from
  drawRegions); click opens the grid (touch: tap twice).
- EIA grids' header (2026-12-19, user: "right now" is misleading for 18-hour-old data): h1 "<name> grid" + "Recent
  hours, as reported to EIA", lede in the past tense naming the hour, "Data through … (N hours ago)", the stale dot
  only after 30 hours. Lede for every grid: biggest source, then wind and solar.
- Fuel lists: other grids' history uses ALL_FUELS (9 fuels); live rows are filled to all 9 and GEN = fuels
  used today or in the history (setGen).
- Why a proxy: NYISO and ISO-NE send no CORS headers. Sources (all public, no keys):
  NYISO mis.nyiso.com/public/csv/{rtfuelmix,realtime(_zone),pal,isolf}/YYYYMMDD*.csv (Eastern prevailing
  time; realtime_zone also holds a 15-minute ADVISORY forecast past now, filtered out; LBMP = energy +
  losses - congestion, so MEC = LBMP - losses + congestion). ISO-NE POST www.iso-ne.com/ws/wsclient with
  _nstmp_requestType = genfuelmix, systemload, fiveminrtlmp (+ _nstmp_zone0=4000 for the hub, whose
  Energy column is the MEC) and fiveminlmplist (zone prices). ISO-NE's newest fuel-mix row can lack
  NetImports. MISO: the proxy appends one point per run from .../ExPost/Current; the page uses it only if
  it covers the whole day so far, else falls back to the Rolling file.
- SPP: portal.spp.org/chart-api/{gen-mix,load-forecast}/asChart (mix covers only 2 hours, so the Worker
  merges each run into the day, mergeDay) and the 5-minute file rtbm-lmp-by-location .../By_Interval/DD/
  RTBM-LMP-SL-YYYYMMDDHHMM.csv (interval ending, Central; hubs SPPNORTH_HUB / SPPSOUTH_HUB, MEC column).
  SPP is NOT scheduled and not in the page: portal.spp.org timed out on every request from the Worker
  (works from the Mac). Its charts send CORS *, so a browser could read them, but the mix covers only 2
  hours and the price files have no CORS.
  ERCOT: www.ercot.com/api/1/services/read/dashboards/{fuel-mix,supply-demand,combine-wind-solar}.json and
  .../dashboards/system-wide-prices.json (rtSppData: 15-minute hub prices; real_time_spp.html answers 403 to
  the Worker; no energy component, so the line is hbHubAvg, labelled "Hub average price" via GRIDS.ercot.mecName/mecDef). CAISO: caiso.com/outlook/
  current/{fuelsource,demand}.csv (Pacific wall time) and OASIS PRC_INTVL_LMP (zip; MCE = energy
  component; OASIS answers 429 if asked more than about once per 5 s, so a failure keeps the last prices).
- Free-plan limits drive the design: 10 ms CPU per cron run and 1,000 KV writes a day, one value per
  group, so 3 groups = 864 writes/day; GROUPS in src/index.js must match crons in wrangler.toml. A new
  grid goes into an existing group (no extra writes) if the CPU fits: nyiso | isone+miso | caiso+ercot.
  Measured on Cloudflare (wrangler tail): 4-11 ms per run, 25+ ms on the first run after a deploy; all
  finished "ok", so the 10 ms limit isn't enforced run by run. New cron schedules took ~10 minutes to start. Local runner without wrangler: node worker/dev/local.mjs 8787, page with
  ?proxy=http://127.0.0.1:8787 (honoured only on localhost). Deploy steps in worker/README.md.
- Not built yet: PJM's live 5-minute data and prices (needs its Data Miner key, which the user is
  requesting), ERCOT history prices (account), SPP prices (portal blocks Cloudflare).

### Price line toggle
- The legend's price entry is a checkbox (buildLegend, `showPrice`, localStorage miso-grid:price = on|off). Off:
  stackChart drops the line, axis, tooltip price and right margin; drawPair skips the price overlay (table stays);
  needsMec() is false, so MISO's ~9 MB today price file isn't fetched until it's switched back on.

### GW / % switch
- #useg (next to the period buttons, #pseg) switches the generation chart between gigawatts and each source's
  share (`sharePct`, localStorage miso-grid:units = gw|pct): stackChart stacks with d3.stackOffsetExpand, y 0-100%,
  tooltip leads with the share. Applies to every view and both charts of a comparison; the price line is unchanged.

### Fuel colours (2026-12-20, user: battery green too close to the blues)
- --bat #7cbf3f (lighter than wind/hydro), dark mode --hyd #325ce3 (#5b8fd0 was nearly wind's colour, dE 4.6) and --nuc
  #e0306e (contrast 3.9 on the dark panel); the status dot has its own --ok. Checked with the dataviz skill's
  validate_palette.js: fuels that can be neighbours in the stack (Nuclear Coal Oil Gas Hydro Other Battery Wind Solar)
  pass dE >= 15 normal and >= 8 protan/deutan in both modes. Kept on purpose: coal grey, other brown, solar yellow (the
  validator flags their lightness/chroma); solar 1.8, battery 2.2, gas 2.4, wind 2.9 contrast on the light panel
  (every chart has named legends and tooltips). Battery sits under Solar only where there's no wind (CAR, FLA, SE,
  TEN), and those grids have ~0 batteries. The plant map uses the same variables (hydro was a fixed #1f5fa8).

### Save as image (long press)
- Long-pressing (600 ms, mouse or touch) any .tile or section.card opens a dialog with a preview and "Download";
  docs/vendor/html-to-image-1.11.13.min.js (MIT, from npm, SRI sha384 in the loader) is loaded on first use only.
  The image gets the grid's name on top (.snaphead) and a caption below (data time, site address). While copying, .snapping hides .seg/.ctrls/.step/.tip and .daybar (day, month and compare pickers; the title names the dates) on the page itself (the library copies each element's on-screen size, so filtering them out left gaps) and every SVG child gets its computed fill/stroke written inline (the copy loses stylesheet SVG rules: map outlines vanished), restored afterwards; hover highlights are overridden. Touch devices with
  navigator.share get the share sheet (Save Image), others a plain download. In-app browsers (IN_APP: X, Facebook, Instagram, LinkedIn, TikTok, Snapchat, Line, Android "; wv)") drop downloads, so there the dialog shows the image as a data URL (hold to save) and says to open the page in a browser. The click that ends a long press is
  swallowed so it doesn't also open a day or a grid.

### Daily history update (GitHub Actions)
- .github/workflows/update-history.yml runs daily 12:41 UTC (and on demand). It runs
  scripts/update_history.py, which fills in missing market days from MISO's market reports:
  YYYYMMDD_sr_gfm.xlsx (real-time fuel mix by hour; the file date is the PUBLISH date, it covers the
  day before) and YYYYMMDD_rt_lmp_final.csv, else _prelim.csv (hourly LMP/MCC/MLC per node; MEC = median
  over the hubs). History starts 2023-01-01 (HISTORY_START; MISO's reports in this format begin there).
  Preliminary prices are upgraded to final for 21 days. Hydro is counted as Other,
  like MISO's live fuel mix. Daily rows are kept forever; miso_history.json also carries the last 8 days
  hourly (week view), and docs/data/hourly/YYYY-MM.json keeps every day's 24 hours (day view). Files are
  rewritten only when their data changes, so a run with nothing new commits nothing.
- Both data workflows share the concurrency group `data-commit` so their pushes don't race.

### Weekly plant-map update (GitHub Actions)
- .github/workflows/update-plants.yml runs Mondays 13:17 UTC (and on demand from the Actions tab).
- It runs scripts/update_plants.py, which reads https://www.eia.gov/electricity/data/eia860m/,
  takes the newest generator file that is really posted (EIA sometimes lists a link before the file
  exists; the script checks for an .xlsx zip signature), filters by Balancing Authority Code (MISO, NYIS,
  ISNE, PJM) and writes docs/data/<grid>_plants.json. The workflow commits only if a file changed.
  EIA answers 403 to browser-like User-Agents ("Mozilla/5.0 ..."), so the script sends a plain tool name.
  The page hides the map if a grid's file is missing.
- EIA publishes 860M monthly, so most weekly runs change nothing.

### Deploy
- Git branch: main. Commits use the GitHub no-reply email (repo-local git config), not a personal address.
- Public repo https://github.com/ejtastad/miso-grid, Pages: Deploy from a branch -> main, folder /docs.
- Live at https://ejtastad.github.io/miso-grid/ — every push to main republishes it,
  including the data commits from both workflows.
- Preview locally: `python3 -m http.server -d docs 8000`, then open http://localhost:8000/

## scripts/ — chart generators (Python, matplotlib, pandas)
- grid_charts.py: per-state generation mix charts (styles A and C) from EIA annual_generation_state.xlsx.
- quad_chart.py / quad_carbon.py: 50-state quad charts (renewable share or lifecycle carbon intensity vs TWh).
- price_scatter.py / price_change.py: retail price vs wind+solar share (EIA-861), level and 2010-2025 change.
- miso_charts.py: MISO week/month/year mix from EIA-930 MISO.xlsx.
- miso_map_approx.py: MISO plant map from EIA-860M.
- coal_charts.py: MISO coal capacity/generation/capacity factor (EIA-923 + 860M).
- price_wind_hourly.py: MISO day-ahead hub prices (docs.misoenergy.org market reports, 2023+) vs wind share, OLS with controls.
- fetch_snapshot.py: snapshot of MISO public API to CSVs (used by the Claude dashboard's hourly refresh).
Scripts reference input files by the paths used when they were written; data files are not included
(re-download from EIA / MISO). Font: Fira Sans.

## Related
- Claude dashboard "MISO grid right now" (artifact) refreshed hourly by a Claude scheduled task
  "MISO dashboard refresh"; redundant once the GitHub page is live.
