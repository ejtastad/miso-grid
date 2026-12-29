"""Week / month / year / day history for every grid except MISO, from EIA-930.

EIA posts the whole EIA-930 data set as six-month CSV files ("BALANCE" files: hourly demand,
day-ahead demand forecast, net generation by fuel and interchange for every balancing authority),
regenerated daily and readable without an API key:
https://www.eia.gov/electricity/gridmonitor/sixMonthFiles/EIA930_BALANCE_2026_Jul_Dec.csv

Writes, for each grid, the same shapes the page already reads for MISO:
  docs/data/<grid>_history.json      daily averages since 2023, plus the last 8 days hourly
  docs/data/hourly/<grid>/YYYY-MM.json every day's 24 hours
Days are the grid's own local STANDARD time (no daylight saving), so every day has 24 hours.
Prices (hourly marginal energy cost, mec_status 2 = final) come from the operators' public archives for
NYISO, ISO-NE, CAISO and ERCOT (its hub average price); the other grids have none (mec = null, mec_status = 0).
PJM's needs an API key.

Also writes "all" (the Lower 48: the sum of EIA's 13 regions) with each region's daily average.

Usage: python scripts/update_grid_history.py          # the current six-month file (+ the previous one early in a half)
       python scripts/update_grid_history.py --all    # every file since 2023 (first run / rebuild)
       python scripts/update_grid_history.py --prices-only   # no EIA files: only fill in missing prices
       python scripts/update_grid_history.py --charge-only   # every file since 2023, but only adds battery charging
       add --only all (or --only nyiso,all) to write just those grids
"""
import csv
import io
import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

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
# "All grids": the Lower 48, the sum of EIA's 13 regions (named here by this site's grids; each region is a
# little larger than its ISO), counted only in hours when every region reported fully. Days in Eastern standard time.
REGIONS = {"miso": "MIDW", "pjm": "MIDA", "spp": "CENT", "ercot": "TEX", "caiso": "CAL", "nyiso": "NY", "isone": "NE",
           "se": "SE", "car": "CAR", "fla": "FLA", "ten": "TEN", "nw": "NW", "sw": "SW"}
ALL_STD = 5
REGION_CODES = set(REGIONS.values())
FILL_DAYS = 7   # a utility's missing hour is filled from the same hour on the nearest day it reported, at most this far
FUELS = ["Nuclear", "Coal", "Oil", "Gas", "Hydro", "Other", "Battery", "Wind", "Solar"]   # the page's order
# column-name fragments of the "(Adjusted)" net generation columns -> the page's fuel
SRC = [("from Coal", "Coal"), ("from Natural Gas", "Gas"), ("from Nuclear", "Nuclear"),
       ("from All Petroleum", "Oil"), ("from Hydropower", "Hydro"), ("from Pumped Storage", "Hydro"),
       ("from Solar with", "Solar"), ("from Wind with", "Wind"), ("from Battery", "Battery"),
       ("from Other Energy Storage", "Battery"), ("from Unknown Energy Storage", "Battery"),
       ("from Geothermal", "Other"), ("from Other Fuel", "Other"), ("from Unknown Fuel", "Other")]
# CAISO reports its batteries to EIA as "Other Fuel Sources" (its Battery Storage column is empty; the hourly values
# match CAISO's own battery figures, +8 GW in the evening, -10 GW charging at midday); every other authority uses Battery
OTHER_IS_BATTERY = {"CISO"}
# Battery charging (GW, positive) is kept beside the generation, as "c" in the month files and charge_* in the summaries:
# the hours when the grid's battery net is below zero. From the first full day each grid reported charging; None before
# that and where nothing was reported. ISO-NE, SPP, PJM, NYISO and Tennessee Valley report no charging. "all" starts
# with ERCOT: before that only CAISO's was reported.
CHARGE_FROM = {g: date.fromisoformat(d) for g, d in {"caiso": "2023-01-01", "ercot": "2024-10-24", "miso": "2025-01-16",
               "nw": "2024-11-19", "sw": "2025-03-20", "se": "2025-01-08", "car": "2025-10-31", "fla": "2025-10-29", "all": "2024-10-24"}.items()}


# ---------- prices: {date: {hour index: mec}} in the grid's standard time ----------
EASTERN = ZoneInfo("America/New_York")
PRICE_UA = {"User-Agent": "Mozilla/5.0 (compatible; miso-grid history; github.com/ejtastad/miso-grid)"}   # ISO-NE redirects plain tool names
PRICE_FETCH_DAYS = 60      # a normal run fetches prices for at most this many days per grid (--all: no limit)
PRICE_KEPT_DAYS = {"caiso": 1150}   # CAISO OASIS keeps only ~39 months of five-minute prices: don't ask for older days


def get(url, ua=PRICE_UA, tries=3):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=ua), timeout=180) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if k == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if k == tries - 1:
                raise
        time.sleep(10 * (k + 1))


def put(out, t_start_utc, std, v):
    """Add a price for the hour (or interval) starting at t_start_utc, filed under the grid's standard-time day/hour."""
    loc = t_start_utc - timedelta(hours=std)
    out.setdefault(loc.date(), {}).setdefault(loc.hour, []).append(v)


def eastern_to_utc(day, hour, fold):
    return datetime(day.year, day.month, day.day, hour, tzinfo=EASTERN, fold=fold).astimezone(timezone.utc).replace(tzinfo=timezone.utc)


NY_ZONES = {"CAPITL", "CENTRL", "DUNWOD", "GENESE", "HUD VL", "LONGIL", "MHK VL", "MILLWD", "N.Y.C.", "NORTH", "WEST"}
def prices_nyiso(days, std):
    """NYISO hourly integrated real-time LBMP by zone, one zip per month. LBMP = energy + losses - congestion."""
    out = {}
    for mo in sorted({d.strftime("%Y%m") for d in days}):
        raw = get(f"http://mis.nyiso.com/public/csv/rtlbmp/{mo}01rtlbmp_zone_csv.zip")
        if not raw:
            continue
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for name in sorted(z.namelist()):
                by = defaultdict(list)
                seen = defaultdict(int)
                for row in csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8-sig")):
                    if row["Name"] not in NY_ZONES:
                        continue
                    ts = datetime.strptime(row["Time Stamp"], "%m/%d/%Y %H:%M")
                    key = (ts, row["Name"])
                    fold = seen[key]; seen[key] += 1       # the repeated 1 AM hour in November
                    try:
                        e = float(row["LBMP ($/MWHr)"]) - float(row["Marginal Cost Losses ($/MWHr)"]) + float(row["Marginal Cost Congestion ($/MWHr)"])
                    except ValueError:
                        continue
                    by[(ts, fold)].append(e)
                for (ts, fold), vals in by.items():
                    put(out, eastern_to_utc(ts.date(), ts.hour, min(fold, 1)), std, statistics.median(vals))
    return out


def prices_isone(days, std):
    """ISO-NE final hourly real-time LMP report, one file per day; the hub's Energy Component is the MEC."""
    out = {}
    for d in sorted(days):
        raw = get(f"https://www.iso-ne.com/histRpts/rt-lmp/lmp_rt_final_{d.strftime('%Y%m%d')}.csv")
        if not raw:
            continue
        for row in csv.reader(io.StringIO(raw.decode("utf-8-sig"))):
            if len(row) < 8 or row[0] != "D" or row[3] != "4000":
                continue
            he, fold = row[2], 0
            if he.endswith("X"):
                he, fold = he[:-1], 1                # the repeated hour when daylight saving ends
            day = datetime.strptime(row[1], "%m/%d/%Y").date()
            try:
                put(out, eastern_to_utc(day, int(he) - 1, fold), std, float(row[7]))
            except ValueError:
                continue
    return out


def prices_caiso(days, std):
    """CAISO OASIS five-minute real-time prices at the NP15 hub; MCE (energy component) is the MEC. 15 days per request."""
    out = {}
    ds = sorted(days)
    i = 0
    while i < len(ds):
        a = ds[i]
        b = a + timedelta(days=15)
        while i < len(ds) and ds[i] < b:
            i += 1
        start = datetime(a.year, a.month, a.day, tzinfo=timezone.utc) + timedelta(hours=std)
        end = min(datetime(b.year, b.month, b.day, tzinfo=timezone.utc) + timedelta(hours=std), datetime.now(timezone.utc))
        url = ("https://oasis.caiso.com/oasisapi/SingleZip?resultformat=6&queryname=PRC_INTVL_LMP&version=3&market_run_id=RTM"
               f"&node=TH_NP15_GEN-APND&startdatetime={start.strftime('%Y%m%dT%H:%M-0000')}&enddatetime={end.strftime('%Y%m%dT%H:%M-0000')}")
        raw = get(url)
        time.sleep(6)                                 # OASIS answers 429 to requests closer than about 5 s
        if not raw or raw[:2] != b"PK":
            continue
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            for name in z.namelist():
                if not name.endswith(".csv"):
                    continue
                for row in csv.DictReader(io.TextIOWrapper(z.open(name), "utf-8-sig")):
                    if row.get("LMP_TYPE") != "MCE":
                        continue
                    t = datetime.fromisoformat(row["INTERVALSTARTTIME_GMT"]).astimezone(timezone.utc)
                    try:
                        put(out, t, std, float(row["VALUE"]))
                    except ValueError:
                        continue
    return out


CENTRAL = ZoneInfo("America/Chicago")
ERCOT_LIST = "https://www.ercot.com/misapp/servlets/IceDocListJsonWS?reportTypeId="
ERCOT_DOC = "https://www.ercot.com/misdownload/servlets/mirDownload?doclookupId="
def prices_ercot(days, std):
    """ERCOT real-time hub average price (HB_HUBAVG, every 15 minutes), the same series as the page's live line.
    Public, no account: report 13061 is one workbook per year (a sheet per month, renewed about weekly); report
    12301 has each interval's own small file for the last week, for the days the workbook doesn't have yet."""
    docs = lambda rid: [d["Document"] for d in json.loads(get(ERCOT_LIST + rid))["ListDocsByRptTypeRes"]["DocumentList"]]
    inner = lambda raw: (lambda z: z.read(z.namelist()[0]))(zipfile.ZipFile(io.BytesIO(raw)))
    got = {}   # interval start (UTC) -> price
    def add(day, he, quarter, repeated, v):   # delivery hour ending 1-24, quarter 1-4, Central prevailing time
        t = datetime(day.year, day.month, day.day, int(he) - 1, 15 * (int(quarter) - 1), tzinfo=CENTRAL, fold=int(repeated == "Y"))
        got[t.astimezone(timezone.utc)] = float(v)
    us = lambda s: datetime.strptime(s, "%m/%d/%Y").date()

    years = {d["FriendlyName"][-4:]: d for d in docs("13061")}
    for y in sorted({d.year for d in days}):
        doc = years.get(str(y))
        want = {d.month for d in days if d.year == y and doc and d.isoformat() <= doc["PublishDate"][:10]}
        if not want:
            continue
        with zipfile.ZipFile(io.BytesIO(inner(get(ERCOT_DOC + doc["DocID"])))) as x:
            strings = ["".join(re.findall(r"<t[^>]*>([^<]*)</t>", si)) for si in re.findall(r"<si>(.*?)</si>", x.read("xl/sharedStrings.xml").decode(), re.S)]
            hub = f"<v>{strings.index('HB_HUBAVG')}</v>"
            for mo in sorted(want):
                name = f"xl/worksheets/Sheet{mo}.xml"
                if name not in x.namelist():
                    continue
                for row in x.read(name).decode().split("</row>"):
                    if hub not in row:
                        continue
                    c = [strings[int(v)] if ' t="s"' in a else v for a, v in re.findall(r"<c( [^>]*)><v>([^<]*)</v>", row)]
                    if len(c) < 7 or c[4] != "HB_HUBAVG":
                        continue
                    # Delivery Date, Hour, Interval, Repeated Hour Flag, Settlement Point Name, Type, Price
                    add(us(c[0]), float(c[1]), float(c[2]), c[3], c[6])

    have = defaultdict(int)
    for t in got:
        have[t.astimezone(CENTRAL).date()] += 1
    names = {(d - timedelta(days=k)).strftime("%Y%m%d") for d in days if have[d] < 92 for k in (0, -1)}   # named by interval end
    recent = [d for d in docs("12301") if d["FriendlyName"].endswith("_csv") and d["FriendlyName"].split("_")[1] in names] if names else []
    def one(d):
        raw = get(ERCOT_DOC + d["DocID"])
        return [r for r in csv.DictReader(io.StringIO(inner(raw).decode("utf-8-sig"))) if r["SettlementPointName"] == "HB_HUBAVG"] if raw else []
    with ThreadPoolExecutor(4) as pool:
        for rows in pool.map(one, recent):
            for r in rows:
                add(us(r["DeliveryDate"]), r["DeliveryHour"], r["DeliveryInterval"], r["DSTFlag"], r["SettlementPointPrice"])
    out = {}
    for t, v in sorted(got.items()):
        put(out, t, std, v)
    return out


PRICE_SOURCES = {"nyiso": prices_nyiso, "isone": prices_isone, "caiso": prices_caiso, "ercot": prices_ercot}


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
                cols.append((i, fuel, "from Other Fuel" in name))
    want = {}
    for g, (kind, code, _) in GRIDS.items():
        want.setdefault((kind, code), []).append(g)
    want[("ba", "MISO")] = ["miso"]          # only for its battery charging: MISO's own reports have none
    bas = acc.get("_ba")
    for row in r:
        gs = want.get(("ba", row[ba_i]), []) + want.get(("region", row[reg_i]), [])
        if not gs and (bas is None or row[reg_i] not in REGION_CODES):
            continue
        t = datetime.strptime(row[utc_i], "%m/%d/%Y %I:%M:%S %p").replace(tzinfo=timezone.utc)
        vals = defaultdict(float)
        seen = False
        bat = row[ba_i] in OTHER_IS_BATTERY
        for i, fuel, other in cols:
            v = num(row[i])
            if v is not None:
                k = "Battery" if bat and other else fuel
                vals[k] += v
                seen = True
                if k == "Battery":
                    vals["_bat"] = 1
        if not seen:
            continue
        if bas is not None and row[reg_i] in REGION_CODES:
            bas[(row[reg_i], row[ba_i])][t] = dict(vals)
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


def charge_of(hours, std, g, sign=-1):
    """{date: [24 hourly GW of battery charging (sign 1: of supply), None where unknown]}"""
    since, by = CHARGE_FROM.get(g), {}
    for t_end, v in hours.items():
        start = t_end - timedelta(hours=1 + std)
        if since and start.date() >= since and v.get("_bat"):
            by.setdefault(start.date(), [None] * 24)[start.hour] = round(max(0.0, sign * v["Battery"]) / 1000, 2)
    return by


def battery_usd(rec, ib):
    """[cost of the power batteries took in, value of what they supplied], $ for the day at each hour's wholesale price;
    None unless at least 20 hours have both a price and charging data. Hourly, because batteries charge when power is
    cheap: a day's average price would hide that."""
    supply = rec.get("s") or [r[ib] for r in rec["h"]]
    hs = [(c, b, r[-1]) for c, b, r in zip(rec.get("c", []), supply, rec["h"]) if c is not None and r[-1] is not None]
    if len(hs) < 20:
        return None
    return [round(sum(c * p for c, _, p in hs) * 1000), round(sum(b * p for _, b, p in hs) * 1000)]


def charge_summary(every, fuels=FUELS):
    """The summaries' charging, from the month files' days: daily averages, the last days by the hour, and daily $."""
    ds = sorted(every)
    known = {d: [x for x in every[d].get("c", []) if x is not None] for d in ds}
    out = {"charge_daily": {d: round(sum(v) / len(v), 3) for d, v in known.items() if len(v) >= 20},
           "charge_hourly": {d: every[d]["c"] for d in ds[-HOURLY_DAYS:] if known[d]}}
    if any("s" in every[d] for d in ds):
        out["supply_hourly"] = {d: every[d]["s"] for d in ds[-HOURLY_DAYS:] if "s" in every[d]}
    usd = {d: u for d in ds if (u := battery_usd(every[d], fuels.index("Battery")))}
    if usd:
        out["battery_usd"] = usd
    return out if out["charge_daily"] else {}


def add_miso_charge(charge, supply):
    """MISO's files are written by update_history.py; only the charging is added here, and "s", EIA's battery supply:
    the dollar totals need both from one source (MISO's own report gives supply that is higher than EIA's net, so with
    EIA's charging the batteries would put out more than they took in)."""
    every = {}
    for p in sorted((DATA / "hourly").glob("*.json")):
        m = json.loads(p.read_text())
        for d, rec in m["days"].items():
            if date.fromisoformat(d) in charge:
                rec["c"], rec["s"] = charge[date.fromisoformat(d)], supply[date.fromisoformat(d)]
        save(p, m)
        every.update(m["days"])
    p = DATA / "miso_history.json"
    m = json.loads(p.read_text())
    save(p, {**m, **charge_summary(every, m["fuels"])})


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


def fill_prices(g, std, all_files):
    """Fill in hourly prices for days that have none yet (normal runs: at most PRICE_FETCH_DAYS days)."""
    files = sorted((DATA / "hourly" / g).glob("*.json"))
    months = {p: json.loads(p.read_text()) for p in files}
    recent = date.today() - timedelta(days=10)
    # no prices yet, or only some hours (retried for 10 days)
    oldest = date.today() - timedelta(days=PRICE_KEPT_DAYS.get(g, 100000))
    need = sorted((date.fromisoformat(d) for m in months.values() for d, rec in m["days"].items()
                   if date.fromisoformat(d) >= oldest and (rec["ms"] == 0 or (rec["ms"] == 1 and date.fromisoformat(d) >= recent))), reverse=True)
    if not all_files:
        need = need[:PRICE_FETCH_DAYS]
    if not need:
        return
    print(f"{g}: fetching prices for {len(need)} days", flush=True)
    try:
        # a standard-time day's last hour can sit in the next day's file (daylight saving time)
        got = PRICE_SOURCES[g](set(need) | {d + timedelta(days=1) for d in need if d < date.today()}, std)
    except Exception as e:                       # a price archive being down must not stop the history update
        print(f"{g}: prices failed: {e}", flush=True)
        return
    for p, m in months.items():
        changed = False
        for d, rec in m["days"].items():
            hours = got.get(date.fromisoformat(d))
            if rec["ms"] == 2 or not hours or len(hours) < 20:
                continue
            for i in range(24):
                if hours.get(i):
                    rec["h"][i][-1] = round(sum(hours[i]) / len(hours[i]), 2)
            rec["ms"] = 2 if len(hours) == 24 else 1
            changed = True
        if changed:
            save(p, m)


def main():
    all_files = "--all" in sys.argv
    today = datetime.now(timezone.utc).date()
    only = sys.argv[sys.argv.index("--only") + 1].split(",") if "--only" in sys.argv else None
    acc = {g: defaultdict(lambda: defaultdict(float)) for g in [*GRIDS, "miso"]}
    acc["_ba"] = defaultdict(dict)   # (region, balancing authority) -> utc hour -> {fuel: MW}
    prices_only, charge_only = "--prices-only" in sys.argv, "--charge-only" in sys.argv
    all_files = all_files or charge_only
    for name in [] if prices_only else halves(all_files, today):
        print("reading", name, flush=True)
        read_file(fetch(name), acc)
    cutoff = None if all_files else today - timedelta(days=REWRITE_DAYS)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for g, (_, code, std) in GRIDS.items():
        if only and g not in only:
            continue
        ok = counts_ok(acc[g])
        days, charge = days_of(ok, std), charge_of(ok, std, g)
        days = {d: h for d, h in days.items() if d >= HISTORY_START and (cutoff is None or d >= cutoff)}
        # merge into the hourly month files (older days stay as they are)
        months = defaultdict(dict)
        for d, h in days.items():
            months[d.strftime("%Y-%m")][d.isoformat()] = h
        for mo, new in months.items():
            p = DATA / "hourly" / g / f"{mo}.json"
            old = json.loads(p.read_text())["days"] if p.exists() else {}
            for d, h in new.items():
                was, c = old.get(d), charge.get(date.fromisoformat(d))   # keep prices already filled in
                if charge_only:
                    if was and c:
                        was["c"] = c
                    continue
                old[d] = {"ms": was["ms"] if was else 0,
                          "h": [row + [was["h"][i][-1] if was else None] for i, row in enumerate(h)], **({"c": c} if c else {})}
            save(p, {"month": mo, "fuels": FUELS, "columns": FUELS + ["mec"],
                     "time": f"24 rows per day, hour ending 1-24, local standard time (UTC-{std}); ms = price status",
                     "days": dict(sorted(old.items()))})
        if g in PRICE_SOURCES and not charge_only:
            fill_prices(g, std, all_files)
        # the summary file is rebuilt from every month file, so a partial run never loses old days
        every = {}
        for p in sorted((DATA / "hourly" / g).glob("*.json")):
            every.update(json.loads(p.read_text())["days"])
        ds = sorted(every)
        def day_mec(rec):
            ps = [r[-1] for r in rec["h"] if r[-1] is not None]
            return round(sum(ps) / len(ps), 2) if len(ps) >= 20 else None
        daily = [[d] + [round(sum(r[i] for r in every[d]["h"]) / 24, 2) for i in range(len(FUELS))]
                 + [day_mec(every[d]), every[d]["ms"] if day_mec(every[d]) is not None else 0] for d in ds]
        hourly = [[d, i + 1] + r for d in ds[-HOURLY_DAYS:] for i, r in enumerate(every[d]["h"])]
        hist = {"source": f"EIA-930 hourly grid data, six-month BALANCE files ({code}); net generation by fuel, adjusted",
                "time": f"days and hour ending in local standard time (UTC-{std})",
                "fuels": FUELS, "daily_columns": ["date"] + FUELS + ["mec", "mec_status"],
                "hourly_columns": ["date", "hour_ending"] + FUELS + ["mec"],
                "daily": daily, "hourly": hourly, "hourly_files": f"data/hourly/{g}/YYYY-MM.json has every day's hours", **charge_summary(every)}
        p = DATA / f"{g}_history.json"
        old = json.loads(p.read_text()) if p.exists() else {}
        old.pop("updated", None)
        if old != hist:
            save(p, {"updated": stamp, **hist})
        print(f"{g}: {len(ds)} days, {ds[0] if ds else '-'} to {ds[-1] if ds else '-'}")

    if not prices_only and (not only or "miso" in only):
        add_miso_charge(charge_of(acc["miso"], ALL_STD, "miso"), charge_of(acc["miso"], ALL_STD, "miso", 1))
    if not prices_only and (not only or "all" in only):
        build_all(acc, cutoff, stamp, charge_only)


def build_all(acc, cutoff, stamp, charge_only=False):
    """The Lower 48: every region's utilities summed, hour by hour; plus each region's daily average.
    Utilities sometimes skip hours or days; each skipped hour takes the utility's value at the same hour on the
    nearest day it reported (up to FILL_DAYS away), so one utility's gap doesn't drop the whole country's day;
    longer gaps are left out."""
    bas = acc["_ba"]
    hours = set().union(*(set(h) for h in bas.values()))
    first = {k: min(h) for k, h in bas.items()}
    last = {k: max(h) for k, h in bas.items()}
    reg = {g: defaultdict(lambda: defaultdict(float)) for g in REGIONS}
    by_code = {c: g for g, c in REGIONS.items()}
    # stop at the last hour every region has reported (utilities report hours late)
    reg_last = defaultdict(lambda: None)
    for (code, ba), t in last.items():
        reg_last[code] = t if reg_last[code] is None else max(reg_last[code], t)
    end = min(reg_last.values())
    hours = {t for t in hours if t <= end}
    for (code, ba), h in bas.items():
        for t in hours:
            if t < first[(code, ba)] or t > last[(code, ba)]:
                continue                               # before it began or after it stopped reporting
            v = h.get(t)
            if v is None:
                for k in range(1, FILL_DAYS + 1):
                    v = h.get(t - timedelta(days=k)) or h.get(t + timedelta(days=k))
                    if v:
                        break
            if v is None:
                continue                               # a longer gap: left out (EIA's own Lower 48 total does the same)
            dst = reg[by_code[code]][t]
            for f, x in v.items():
                dst[f] += x
    common = hours
    total = {t: {f: sum(reg[g][t][f] for g in REGIONS) for f in [*FUELS, "_bat"]} for t in common}
    charge = charge_of(total, ALL_STD, "all")
    days = {d: h for d, h in days_of(total, ALL_STD).items() if d >= HISTORY_START and (cutoff is None or d >= cutoff)}
    per = {g: days_of({t: reg[g][t] for t in common}, ALL_STD) for g in REGIONS}
    months = defaultdict(dict)
    for d, h in days.items():
        months[d.strftime("%Y-%m")][d.isoformat()] = h
    for mo, new in months.items():
        p = DATA / "hourly" / "all" / f"{mo}.json"
        old = json.loads(p.read_text()) if p.exists() else {"days": {}, "regions": {}}
        for d, h in new.items():
            dd = date.fromisoformat(d)
            c = {"c": charge[dd]} if dd in charge else {}
            if charge_only:
                if d in old["days"]:
                    old["days"][d].update(c)
                continue
            old["days"][d] = {"ms": 0, "h": [row + [None] for row in h], **c}
            old["regions"][d] = {g: [round(sum(r[i] for r in per[g][dd]) / 24, 2) for i in range(len(FUELS))] for g in REGIONS}
        save(p, {"month": mo, "fuels": FUELS, "columns": FUELS + ["mec"],
                 "time": f"24 rows per day, hour ending 1-24, Eastern standard time (UTC-{ALL_STD}); no prices",
                 "days": dict(sorted(old["days"].items())), "region_columns": FUELS,
                 "regions": dict(sorted(old["regions"].items()))})
    every, regions = {}, {}
    for p in sorted((DATA / "hourly" / "all").glob("*.json")):
        m = json.loads(p.read_text())
        every.update(m["days"]); regions.update(m["regions"])
    ds = sorted(every)
    daily = [[d] + [round(sum(r[i] for r in every[d]["h"]) / 24, 2) for i in range(len(FUELS))] + [None, 0] for d in ds]
    hourly = [[d, i + 1] + r for d in ds[-HOURLY_DAYS:] for i, r in enumerate(every[d]["h"])]
    # each region's average over the windows the page's Week / Month / Year views show
    def window(n):
        last = ds[-n:]
        return {g: [round(sum(regions[d][g][i] for d in last) / len(last), 2) for i in range(len(FUELS))] for g in REGIONS}
    hist = {"source": "EIA-930 hourly grid data, six-month BALANCE files; the sum of EIA's 13 Lower 48 regions, net generation by fuel, adjusted",
            "time": f"days and hour ending in Eastern standard time (UTC-{ALL_STD})",
            "fuels": FUELS, "daily_columns": ["date"] + FUELS + ["mec", "mec_status"],
            "hourly_columns": ["date", "hour_ending"] + FUELS + ["mec"],
            "daily": daily, "hourly": hourly, "hourly_files": "data/hourly/all/YYYY-MM.json has every day's hours and each region's daily average",
            "regions": {"week": window(7), "month": window(30), "year": window(365)}, **charge_summary(every)}
    p = DATA / "all_history.json"
    old = json.loads(p.read_text()) if p.exists() else {}
    old.pop("updated", None)
    if old != hist:
        save(p, {"updated": stamp, **hist})
    print(f"all: {len(ds)} days, {ds[0] if ds else '-'} to {ds[-1] if ds else '-'}")


if __name__ == "__main__":
    main()
