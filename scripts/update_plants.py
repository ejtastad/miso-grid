"""Download EIA's latest EIA-860M generator inventory and write MISO plant data for the website map.

Output: docs/data/miso_plants.json
  {"as_of": "...", "source": url, "updated": iso, "fuels": [...], "gw": {fuel: GW},
   "plants": [[lon, lat, mw, fuel_index, name, state], ...]}
Run from the repo root:  python scripts/update_plants.py
"""
import io, json, re, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd

PAGE = "https://www.eia.gov/electricity/data/eia860m/"
OUT = Path("docs/data/miso_plants.json")
UA = {"User-Agent": "Mozilla/5.0 (miso-grid map updater)"}
FUELS = ["Coal", "Natural gas", "Nuclear", "Wind", "Solar", "Hydro", "Storage", "Oil, biomass & other"]
COAL = {"BIT", "SUB", "LIG", "RC", "PC", "SGC", "WC", "ANT"}
GAS = {"NG", "OG", "BFG"}


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
        return r.read()


def group(code, mover):
    if code in COAL: return "Coal"
    if code in GAS: return "Natural gas"
    if code == "NUC": return "Nuclear"
    if (code == "WAT" and mover == "PS") or code == "MWH": return "Storage"
    if code == "WAT": return "Hydro"
    if code == "WND": return "Wind"
    if code == "SUN": return "Solar"
    return "Oil, biomass & other"


def main():
    html = fetch(PAGE).decode("utf-8", "ignore")
    links = re.findall(r'href="([^"]*generator\d{4}\.xlsx)"', html)
    if not links:
        sys.exit("No EIA-860M file link found on " + PAGE)
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    url = raw = None
    for link in links:  # newest first; EIA sometimes lists a file before it is posted
        u = "https://www.eia.gov" + link if link.startswith("/") else link
        if old.get("source") == u and "--force" not in sys.argv:
            print("Already up to date:", u.rsplit("/", 1)[-1])
            return
        data = fetch(u)
        if data[:2] == b"PK":  # a real .xlsx (zip), not a redirect page
            url, raw = u, data
            break
    if raw is None:
        sys.exit("None of the EIA-860M links returned a spreadsheet")
    name = url.rsplit("/", 1)[-1]
    head = pd.read_excel(io.BytesIO(raw), sheet_name="Operating", header=None, nrows=1).iloc[0, 0]
    g = pd.read_excel(io.BytesIO(raw), sheet_name="Operating", header=2)
    g = g[g["Balancing Authority Code"] == "MISO"].copy()
    g["fuel"] = [group(e, p) for e, p in zip(g["Energy Source Code"], g["Prime Mover Code"])]
    g["mw"] = pd.to_numeric(g["Nameplate Capacity (MW)"], errors="coerce").fillna(0)
    p = (g.groupby(["Plant ID", "fuel"])
          .agg(mw=("mw", "sum"), lat=("Latitude", "first"), lon=("Longitude", "first"),
               name=("Plant Name", "first"), st=("Plant State", "first"))
          .reset_index().dropna(subset=["lat", "lon"]).sort_values("mw", ascending=False))
    plants = [[round(float(r.lon), 4), round(float(r.lat), 4), round(float(r.mw), 1), FUELS.index(r.fuel), str(r.name), str(r.st)]
              for r in p.itertuples()]
    gw = (g.groupby("fuel").mw.sum() / 1000).round(1).reindex(FUELS).fillna(0).to_dict()
    m = re.search(r"as of (\w+ \d{4})", str(head))
    out = {"as_of": m.group(1) if m else name, "source": url,
           "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
           "plant_count": int(p["Plant ID"].nunique()), "fuels": FUELS, "gw": gw, "plants": plants}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    print(f"Wrote {OUT}: {out['plant_count']} plants, {len(plants)} dots, as of {out['as_of']}")


if __name__ == "__main__":
    main()
