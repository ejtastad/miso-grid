# U.S. grids right now

A live view of U.S. power grids: electricity by source, wholesale prices, estimated CO2, battery charging, demand
and a power plant map. It opens on MISO; the picker has NYISO, ISO-NE, ERCOT, CAISO, PJM, SPP, six more regions
and the Lower 48 as a whole.

- MISO's live data comes straight from its public API, every 5 minutes, in your browser. NYISO, ISO-NE, ERCOT and
  CAISO come through a small proxy (`worker/`), also every 5 minutes. The other regions are hourly EIA data, about
  half a day old.
- Any day, week, month, year or custom range since January 1, 2023 can be shown and compared with another. Daily
  GitHub Actions add the newest days from MISO's market reports, EIA's hourly grid data and the operators' price archives.
- A weekly GitHub Action refreshes the power plant map from EIA's monthly generator inventory (EIA-860M).
- Press and hold any tile, chart or map to save it as an image.

The page lives in `docs/` and is served by GitHub Pages.

Not affiliated with MISO, EIA or any grid operator.
