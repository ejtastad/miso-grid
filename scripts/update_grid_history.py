"""Week / month / year / day history for every grid except MISO, from EIA-930.

EIA posts the whole EIA-930 data set as six-month CSV files ("BALANCE" files: hourly demand,
day-ahead demand forecast, net generation by fuel and interchange for every balancing authority),
regenerated daily and readable without an API key:
https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_2026_Jul_Dec.csv

Writes, for each grid, the same shapes the page already reads for MISO:
  docs/data/<grid>_history.json      daily averages since 2023, plus the last 8 days hourly
  docs/data/hourly/<grid>/YYYY-MM.json every day's 24 hours
Days are the grid's own local STANDARD time (no daylight saving), so every day has 24 hours.
There are no prices yet (mec = null, mec_status = 0).

Usage: python scripts/update_grid_history.py          # the current six-month file (+ the previous one early in a half)
       python scripts/update_grid_history.py --all    # every file since 2023 (first run / rebuild)
"""
import csv
import io
import json
import sys
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

BASE = "https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/"
UA = {"User-Agent": "miso-grid-history-updater/1.0 (+https://github.com/ejtastad/miso-grid)"}   # EIA 403s browser-like UAs
DATA = Path("docs/data")
HISTORY_START = date(2023, 1, 1)
HOURLY_DAYS = 8
REWRITE_DAYS = 45      # EIA revises recent data; days older than this are left alone on a normal run

# grid -> (match on "ba" or "region", code, hours behind UTC in standard time)
GRIDS = {
    "nyiso": ("ba", "NYIS", 5), "isone": ("ba", "ISNE", 5), "pjm": ("region", "MIDA", 5),
    "spp": ("region", "CENT", 6), "ercot": ("ba", "ERCO", 6), "caiso": ("ba", "CISO", 8),
    "se": ("region", "SE", 5), "car": ("region", "CAR", 5), "fla": ("region", "FLA", 5),
    "ten": ("region", "TEN", 6), "nw": ("region", "NW", 8), "sw": ("region", "SW", 7),
}
FUELS = ["Nuclear", "Coal", "Oil", "Gas", "Hydro", "Other", "Battery", "Wind", "Solar"]   # the page's order
# column-name fragments of the "(Adjusted)" net generation columns -> the page's fuel
SRC = [("from Coal", "Coal"), ("from Natural Gas", "Gas"), ("from Nuclear", "Nuclear"),
       ("from All Petroleum", "Oil"), ("from Hydropower", "Hydro"), ("from Pumped Storage", "Hydro"),
       ("from Solar with", "Solar"), ("from Wind with", "Wind"), ("from Battery", "Battery"),
       ("from Other Energy Storage", "Battery"), ("from Unknown Energy Storage", "Battery"),
       ("from Geothermal", "Other"), ("from Other Fuel", "Other"), ("from Unknown Fuel", "Other")]


def halves(all_files, today):
    """Six-month file names, oldest first."""
    out, y, h = [], HISTORY_START.year, 0
    while (y, h) <= (today.year, 0 if today.month <= 6 else 1):
        out.append(f"EIA930_BALANCE_{y}_{'Jan_Jun' if h == 0 else 'Jul_Dec'}.csv")
        y, h = (y, 1) if h == 0 else (y + 1, 0)
    if all_files:
        return out
    early = today.month in (1, 7) and today.day <= 20   # the old half still gets late data and revisions
    return out[-2:] if early else out[-1:]


def fetch(name):
    with urllib.request.urlopen(urllib.request.Request(BASE + name, headers=UA), timeout=300) as r:
        return r.read().decode("utf-8-sig")


def num(s):
    s = s.replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def read_file(text, acc):
    """acc[grid][utc_end_hour][fuel or '_n'] += MW, summed over the grid's balancing authorities."""
    r = csv.reader(io.StringIO(text))
    head = next(r)
    ba_i, utc_i = head.index("Balancing Authority"), head.index("UTC Time at End of Hour")
    reg_i = head.index("Region")
    cols = []
    for i, name in enumerate(head):
        if name.startswith("Net Generation (MW) from") and name.endswith("(Adjusted)"):
            fuel = next((f for frag, f in SRC if frag in name), None)
            if fuel is None and "Solar" in name:
                fuel = "Solar"    # EIA misspells one solar column ("witho")
            if fuel is None and "Wind" in name:
                fuel = "Wind"
            if fuel:
                cols.append((i, fuel))
    want = {}
    for g, (kind, code, _) in GRIDS.items():
        want.setdefault((kind, code), []).append(g)
    for row in r:
        gs = want.get(("ba", row[ba_i]), []) + want.get(("region", row[reg_i]), [])
        if not gs:
            continue
        t = datetime.strptime(row[utc_i], "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=timezone.utc)
        vals = defaultdict(float)
        seen = False
        for i, fuel in cols:
            v = num(row[i])
            if v is not None:
                vals[fuel] += v
                seen = True
        if not seen:
            continue
        for g in gs:
            h = acc[g][t]
            for f, v in vals.items():
                h[f] += v
            h["_n"] += 1


def days_of(hours, std):
    """{date: [24 rows of GW per fuel]} for days with all 24 hours, in local standard time."""
    by = defaultdict(dict)
    for t_end, v in hours.items():
        start = t_end - timedelta(hours=1 + std)    # the hour's start, local standard time
        by[start.date()][start.hour] = [round(max(0.0, v[f]) / 1000, 2) for f in FUELS]
    # a region's hour counts only if as many of its authorities reported as usually do
    return {d: [hs[i] for i in range(24)] for d, hs in by.items() if len(hs) == 24}


def counts_ok(hours):
    """Drop hours where fewer authorities reported than usual for that region that month
    (authorities join and leave over the years, so "usual" is judged month by month)."""
    by = defaultdict(list)
    for t, v in hours.items():
        by[(t.year, t.month)].append(v["_n"])
    usual = {k: sorted(ns)[len(ns) // 2] for k, ns in by.items()}
    return {t: v for t, v in hours.items() if v["_n"] >= usual[(t.year, t.month)]}


def save(path, data):
    text = json.dumps(data, separators=(",", ":"))
    if path.exists() and path.read_text() == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return True


def main():
    all_files = "--all" in sys.argv
    today = datetime.now(timezone.utc).date()
    acc = {g: defaultdict(lambda: defaultdict(float)) for g in GRIDS}
    for name in halves(all_files, today):
        print("reading", name, flush=True)
        read_file(fetch(name), acc)
    cutoff = None if all_files else today - timedelta(days=REWRITE_DAYS)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for g, (_, code, std) in GRIDS.items():
        days = days_of(counts_ok(acc[g]), std)
        days = {d: h for d, h in days.items() if d >= HISTORY_START and (cutoff is None or d >= cutoff)}
        # merge into the hourly month files (older days stay as they are)
        months = defaultdict(dict)
        for d, h in days.items():
            months[d.strftime("%Y-%m")][d.isoformat()] = h
        for mo, new in months.items():
            p = DATA / "hourly" / g / f"{mo}.json"
            old = json.loads(p.read_text())["days"] if p.exists() else {}
            for d, h in new.items():
                old[d] = {"ms": 0, "h": [row + [None] for row in h]}
            save(p, {"month": mo, "fuels": FUELS, "columns": FUELS + ["mec"],
                     "time": f"24 rows per day, hour ending 1-24, local standard time (UTC-{std}); ms = price status",
                     "days": dict(sorted(old.items()))})
        # the summary file is rebuilt from every month file, so a partial run never loses old days
        every = {}
        for p in sorted((DATA / "hourly" / g).glob("*.json")):
            every.update(json.loads(p.read_text())["days"])
        ds = sorted(every)
        daily = [[d] + [round(sum(r[i] for r in every[d]["h"]) / 24, 2) for i in range(len(FUELS))] + [None, 0] for d in ds]
        hourly = [[d, i + 1] + r for d in ds[-HOURLY_DAYS:] for i, r in enumerate(every[d]["h"])]
        hist = {"source": f"EIA-930 hourly grid data, six-month BALANCE files ({code}); net generation by fuel, adjusted",
                "time": f"days and hour ending in local standard time (UTC-{std})",
                "fuels": FUELS, "daily_columns": ["date"] + FUELS + ["mec", "mec_status"],
                "hourly_columns": ["date", "hour_ending"] + FUELS + ["mec"],
                "daily": daily, "hourly": hourly, "hourly_files": f"data/hourly/{g}/YYYY-MM.json has every day's hours"}
        p = DATA / f"{g}_history.json"
        old = json.loads(p.read_text()) if p.exists() else {}
        old.pop("updated", None)
        if old != hist:
            save(p, {"updated": stamp, **hist})
        print(f"{g}: {len(ds)} days, {ds[0] if ds else '-'} to {ds[-1] if ds else '-'}")


if __name__ == "__main__":
    main()
