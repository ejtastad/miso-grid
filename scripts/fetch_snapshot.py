"""Fetch MISO public-api data and write dashboard CSVs (times converted from MISO's EST to US Central)."""
import json, urllib.request, csv, sys, os
from datetime import datetime
import pandas as pd

OUT = sys.argv[1] if len(sys.argv) > 1 else "snap"
os.makedirs(OUT, exist_ok=True)
BASE = "https://public-api.misoenergy.org/api/"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=60) as r:
        return json.load(r)


def ct(s, fmt=None):
    """MISO timestamps are Eastern Standard Time all year (UTC-5) -> America/Chicago."""
    t = pd.to_datetime(s, format=fmt)
    if isinstance(t, pd.Series):
        return t.dt.tz_localize("Etc/GMT+5").dt.tz_convert("America/Chicago").dt.tz_localize(None)
    return t.tz_localize("Etc/GMT+5").tz_convert("America/Chicago").tz_localize(None)


# fuel mix today, 5-minute, wide
fm = pd.DataFrame(get("FuelMix/Today")["Fuel"]["Type"])
fm["time"] = ct(fm.INTERVALEST)
fm["mw"] = pd.to_numeric(fm.ACT, errors="coerce")
w = fm.pivot_table(index="time", columns="CATEGORY", values="mw", aggfunc="sum").sort_index()
w = w.rename(columns={"Natural Gas": "Gas", "Battery Storage": "Battery"})
cols = [c for c in ["Nuclear", "Coal", "Gas", "Wind", "Solar", "Battery", "Other", "Imports"] if c in w.columns]
w = w[cols]
gen_tot = w.drop(columns=["Imports"], errors="ignore").clip(lower=0).sum(axis=1)
w = w[gen_tot > 0.6 * gen_tot.median()]   # skip intervals MISO has only partly reported
w = w.reset_index()
w["time"] = w.time.dt.strftime("%Y-%m-%dT%H:%M")
w.to_csv(f"{OUT}/fuelmix_today.csv", index=False)

# wind and solar, forecast vs actual, hourly (today + tomorrow forecast)
ws = pd.DataFrame(get("WindSolar/GetCombined")["instance"])
ws["time"] = ct(ws.ForecastDateTimeEST).dt.strftime("%Y-%m-%dT%H:%M")
ws = ws.rename(columns={"ForecastWindValue": "wind_forecast", "ActualWindValue": "wind_actual",
                        "ForecastSolarValue": "solar_forecast", "ActualSolarValue": "solar_actual"})
ws[["time", "wind_forecast", "wind_actual", "solar_forecast", "solar_actual"]].to_csv(f"{OUT}/wind_solar.csv", index=False)

# hub prices (5-minute ex-ante, current interval)
lmp = get("MarketPricing/GetExAnteLmp")["LMPData"]
iv = lmp["ExAnteLMP"]["HourAndMin"]
day = datetime.now().strftime("%Y-%m-%d")
hubs = pd.DataFrame(lmp["ExAnteLMP"]["Hub"]); hubs = hubs[hubs.name.str.endswith(".HUB")]
hubs["hub"] = hubs.name.str.replace(".HUB", "", regex=False).str.title().replace({"Minn": "Minnesota", "Ms": "Mississippi"})
for c in ["LMP", "congestion", "loss"]: hubs[c] = pd.to_numeric(hubs[c])
hubs["time"] = ct(f"{lmp['RefId'][:11]} {iv}", "%d-%b-%Y %H:%M").strftime("%Y-%m-%dT%H:%M")
hubs.rename(columns={"LMP": "price"})[["hub", "price", "congestion", "loss", "time"]].to_csv(f"{OUT}/hub_prices.csv", index=False)

# load: measured 5-minute demand plus hourly medium-term forecast
li = get("RealTimeTotalLoad")["LoadInfo"]
date = pd.to_datetime(li["RefId"][:11], format="%d-%b-%Y")
rows = []
for x in li["MediumTermLoadForecast"]:
    t = ct(date + pd.Timedelta(hours=int(x["Forecast"]["HourEnding"]) - 1))
    rows.append({"time": t.strftime("%Y-%m-%dT%H:%M"), "forecast_mw": float(x["Forecast"]["LoadForecast"]), "actual_mw": None})
for x in li["FiveMinTotalLoad"]:
    h, mi = map(int, x["Load"]["Time"].split(":"))
    t = ct(date + pd.Timedelta(minutes=h * 60 + mi))
    rows.append({"time": t.strftime("%Y-%m-%dT%H:%M"), "forecast_mw": None, "actual_mw": float(x["Load"]["Value"])})
pd.DataFrame(rows).sort_values("time").to_csv(f"{OUT}/load.csv", index=False)

# snapshot figures
snap = get("Snapshot")
names = {"Current Demand (MW)": "demand_mw", "Forecasted Peak Demand (MW)": "peak_forecast_mw",
         "Marginal Energy Cost ($/MWh)": "marginal_cost", "Scheduled Imports (-) / Exports (+) (MW)": "net_exports_mw"}
row = {}
for s in snap:
    k = names.get(s["t"])
    if k: row[k] = float(s["v"].replace("$", "").replace(",", ""))
row["fetched"] = datetime.now().strftime("%Y-%m-%dT%H:%M")
pd.DataFrame([row]).to_csv(f"{OUT}/snapshot.csv", index=False)
print("ok", w.time.iloc[-1], iv, row)
