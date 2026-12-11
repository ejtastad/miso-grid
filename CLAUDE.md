# MISO grid project

Energy-transition charts and a live MISO grid page.

## site/index.html — live page for GitHub Pages
- Single static file. In the visitor's browser it fetches MISO's public API
  (https://public-api.misoenergy.org/api/..., CORS allows any origin) every 5 minutes.
- Endpoints used: FuelMix/Today, WindSolar/GetCombined, RealTimeTotalLoad,
  MarketPricing/GetExAnteLmp, Snapshot.
- MISO timestamps are Eastern Standard Time all year (UTC-5); the page shows Central time.
- Loads d3 7.9.0 from cdnjs and Fira Sans from Google Fonts.
- Partly reported 5-minute fuel-mix intervals (total < 60% of the day's median) are skipped.
- Demand "actual" = RealTimeTotalLoad.FiveMinTotalLoad (measured); forecast = MediumTermLoadForecast.
  ClearedMW is NOT actual demand.

### Deploy
- Local folder: ~/Documents/Projects/miso-grid (git, branch main). Repo name: `miso-grid`.
- .github/workflows/pages.yml publishes the site/ folder (only) to GitHub Pages on every push to
  main that touches site/. Pages source must be set to "GitHub Actions" (Settings -> Pages), not
  "Deploy from a branch" (branch deploys can only serve / or /docs, not /site).
- Live at https://<user>.github.io/miso-grid/
- Preview locally: `python3 -m http.server -d site 8000`, then open http://localhost:8000/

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
