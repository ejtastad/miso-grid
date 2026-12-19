# Grid proxy (Cloudflare Worker)

Serves the live page's data for grids whose sites a browser page can't read directly (NYISO, ISO-NE,
ERCOT, CAISO),
plus MISO's price line for today (so the page doesn't need MISO's 9 MB whole-day file).

- Every 5 minutes three cron runs fetch the operators' public data, cut it down to what the page draws
  (about 12 KB per grid) and store it in Workers KV. Page requests only read KV.
- `GET /live/<grid>` (grid = nyiso, isone, ercot, caiso, miso, and from EIA: pjm, spp, se, car, fla, ten, nw, sw, and all = the Lower 48 total plus each region's latest hour) returns that grid; `GET /status` shows when each
  grid last refreshed and the last error. Read-only, no visitor data. The EIA grids use the user's free EIA
  API key, stored only as the Worker secret EIA_KEY (`npx wrangler secret put EIA_KEY`), never in the repo.
- Fits the free plan: 10 ms CPU per run (grids split over three 5-minute schedules plus a 15-minute one for EIA), 960 of 1,000 KV writes a day.

## Deploy (once)

```bash
cd worker
npx wrangler login                    # opens Cloudflare in the browser
npx wrangler kv namespace create GRID # prints an id: put it in wrangler.toml
npx wrangler deploy                   # prints https://grid-proxy.<your-subdomain>.workers.dev
```

The workers.dev subdomain is public (it goes into the page), so pick one without personal details.
Then set that URL in docs/index.html (`window.__proxy = ... || 'https://...'`) and push.
Deployed 2026-12-19 at https://grid-proxy.power-grid-data.workers.dev (KV id in wrangler.toml).

## Run locally (no wrangler needed)

```bash
node worker/dev/local.mjs 8787
```

Then open the page with `?proxy=http://127.0.0.1:8787` (honoured only on localhost), for example
http://127.0.0.1:8000/?proxy=http://127.0.0.1:8787#grid=nyiso
