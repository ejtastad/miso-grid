# MISO grid right now

A live view of the Midcontinent ISO power grid: generation by fuel, wind and solar vs forecast,
demand, and wholesale prices at each trading hub. Data comes straight from MISO's public API
and refreshes every 5 minutes in your browser.

The page lives in `docs/` and is served by GitHub Pages. A weekly GitHub Action refreshes the power plant map from EIA's monthly generator inventory (EIA-860M). Pick any single day or month and compare it with another day, or with the same month in an earlier year. A daily GitHub Action adds the previous day to the day, week, month and year views (generation by fuel and marginal energy cost) from MISO's market reports, which go back to January 1, 2023.

Not affiliated with MISO.
