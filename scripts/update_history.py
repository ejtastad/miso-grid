"""Build the week / month / year history behind the website's generation chart.

Output: docs/data/miso_history.json
  {"updated": iso, "fuels": [...], "price": "...",
   "daily":  [[market_date, <GW average per fuel>..., mec_avg, mec_status], ...]   every day kept
   "hourly": [[market_date, hour_ending, <GW per fuel>..., mec], ...]             last HOURLY_DAYS days}
  mec_status: 2 = final prices, 1 = preliminary, 0 = no prices yet.

Sources (MISO market reports, https://docs.misoenergy.org/marketreports/):
  YYYYMMDD_sr_gfm.xlsx       real-time generation fuel mix by hour. The date in the name is the
                             publish date; it covers the previous market day.
  YYYYMMDD_rt_lmp_final.csv  real-time hourly LMP, MCC and MLC for every node (final about 5 days
  YYYYMMDD_rt_lmp_prelim.csv later; preliminary the next morning). Named for the market day.
Marginal energy cost (MEC) = LMP - MCC - MLC, the same at every node; the median over the hubs
removes rounding noise.
MISO hours are Eastern Standard Time all year, hour ending 1-24.

Run from the repo root:  python scripts/update_history.py [--days N]
Fetches only what is missing, so the first run backfills a year and later runs add a day.
"""
import csv, io, json, statistics, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd

BASE = "https://docs.misoenergy.org/marketreports/"
OUT = Path("docs/data/miso_history.json")
UA = {"User-Agent": "Mozilla/5.0 (miso-grid history updater)"}
FUELS = ["Nuclear", "Coal", "Gas", "Other", "Battery", "Wind", "Solar"]   # the website's order
GFM = {"Nuclear": ["Nuclear"], "Coal": ["Coal"], "Gas": ["Gas"], "Other": ["Hydro", "Other"],
       "Battery": ["Storage"], "Wind": ["Wind"], "Solar": ["Solar"]}      # MISO's live fuel mix counts hydro as Other
HOURLY_DAYS = 8
REFETCH_PRICE_DAYS = 21   # keep looking for final prices this long


def fetch(url):
    """Bytes, or None for a file MISO hasn't posted (404). Retries network errors."""
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            err = e
        except Exception as e:  # timeouts, resets
            err = e
        time.sleep(2 * (attempt + 1))
    print("  gave up on", url, err)
    return None


def gen_for(day):
    """{fuel: [24 GW values]} for a market day, or None if MISO hasn't posted it."""
    raw = fetch(f"{BASE}{(day + timedelta(days=1)):%Y%m%d}_sr_gfm.xlsx")
    if not raw or raw[:2] != b"PK":
        return None
    g = pd.read_excel(io.BytesIO(raw), sheet_name="RT Generation Fuel Mix", header=None)
    if f"Market Date:  {day:%Y-%m-%d}" not in str(g.iloc[2, 0]):
        print("  unexpected market date in fuel mix file for", day, g.iloc[2, 0])
        return None
    head = [str(v).strip() for v in g.iloc[4]]
    he = head.index("HE")                      # start of the MISO-wide block at the right
    col = {name: he + i for i, name in enumerate(head[he:])}
    rows = g.iloc[5:29]
    if [int(v) for v in rows.iloc[:, he]] != list(range(1, 25)):
        print("  unexpected hour layout in fuel mix file for", day)
        return None
    out = {}
    for fuel, parts in GFM.items():
        vals = [0.0] * 24
        for p in parts:
            if p in col:
                vals = [a + max(0.0, float(b) if pd.notna(b) else 0.0) / 1000 for a, b in zip(vals, rows.iloc[:, col[p]])]
        out[fuel] = vals
    return out


def mec_for(day):
    """(24 hourly MEC values, status 2 final / 1 preliminary) or (None, 0)."""
    for kind, status in (("final", 2), ("prelim", 1)):
        raw = fetch(f"{BASE}{day:%Y%m%d}_rt_lmp_{kind}.csv")
        if not raw:
            continue
        parts = {}
        for r in csv.reader(io.StringIO(raw.decode("utf-8", "ignore"))):
            if len(r) >= 27 and r[0].endswith(".HUB") and r[2] in ("LMP", "MCC", "MLC"):
                try:
                    parts.setdefault(r[0], {})[r[2]] = [float(x) for x in r[3:27]]
                except ValueError:
                    pass
        hubs = [v for v in parts.values() if len(v) == 3]
        if not hubs:
            continue
        return [round(statistics.median(h["LMP"][i] - h["MCC"][i] - h["MLC"][i] for h in hubs), 2) for i in range(24)], status
    return None, 0


def main():
    days_back = int(sys.argv[sys.argv.index("--days") + 1]) if "--days" in sys.argv else 366
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    daily = {r[0]: r for r in old.get("daily", [])}
    hourly = {}
    for r in old.get("hourly", []):
        hourly.setdefault(r[0], []).append(r)
    today_est = (datetime.now(timezone.utc) - timedelta(hours=5)).date()
    last = today_est - timedelta(days=1)       # the latest complete market day
    added = upgraded = 0
    for n in range(days_back, 0, -1):
        day = today_est - timedelta(days=n)
        key = day.isoformat()
        have = daily.get(key)
        age = (last - day).days
        if have and (have[-1] == 2 or age > REFETCH_PRICE_DAYS):
            continue
        if have:                               # only the prices can still change
            mec, status = mec_for(day)
            if status > have[-1]:
                have[-2], have[-1] = round(sum(mec) / 24, 2), status
                for r in hourly.get(key, []):
                    r[-1] = mec[r[1] - 1]
                upgraded += 1
            continue
        gen = gen_for(day)
        if gen is None:
            print("  no fuel mix yet for", key)
            continue
        mec, status = mec_for(day)
        daily[key] = [key] + [round(sum(gen[f]) / 24, 2) for f in FUELS] + \
                     [round(sum(mec) / 24, 2) if mec else None, status]
        hourly[key] = [[key, h + 1] + [round(gen[f][h], 2) for f in FUELS] + [mec[h] if mec else None]
                       for h in range(24)]
        added += 1
        print(f"  {key}: added (prices {['missing', 'preliminary', 'final'][status]})")
        time.sleep(0.2)                        # be gentle with MISO's server
    if not daily:
        sys.exit("No history could be built")
    keep = sorted(daily)[-HOURLY_DAYS:]
    out = {"updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "source": "MISO market reports: real-time generation fuel mix (sr_gfm) and real-time LMPs (rt_lmp)",
           "time": "market days and hour ending in Eastern Standard Time",
           "fuels": FUELS,
           "daily_columns": ["date"] + FUELS + ["mec", "mec_status"],
           "hourly_columns": ["date", "hour_ending"] + FUELS + ["mec"],
           "daily": [daily[k] for k in sorted(daily)],
           "hourly": [r for k in keep for r in sorted(hourly.get(k, []), key=lambda r: r[1])]}
    if not all(k in hourly for k in keep):
        print("  note: some recent days have no hourly detail")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    print(f"Wrote {OUT}: {len(daily)} days ({sorted(daily)[0]} to {sorted(daily)[-1]}), "
          f"{added} added, {upgraded} with newer prices")


if __name__ == "__main__":
    main()
