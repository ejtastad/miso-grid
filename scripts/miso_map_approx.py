"""Map of MISO power plants (EIA-860M, operating) sized by capacity, colored by fuel, with approximate footprint."""
import json, textwrap
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import PathPatch
from matplotlib.path import Path
from pyproj import Transformer
from shapely.geometry import shape, Point, MultiPolygon, Polygon
from shapely.ops import unary_union, transform

plt.rcParams.update({"font.family": "Fira Sans"})
TR = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)   # CONUS Albers equal-area
proj = lambda geom: transform(lambda x, y, z=None: TR.transform(x, y), geom)

g = pd.read_pickle("miso_gens.pkl")
COAL = {"BIT", "SUB", "LIG", "RC", "PC", "SGC", "WC", "ANT"}
GAS = {"NG", "OG", "BFG"}
def group(r):
    e, pm = r["Energy Source Code"], r["Prime Mover Code"]
    if e in COAL: return "Coal"
    if e in GAS: return "Natural gas"
    if e == "NUC": return "Nuclear"
    if e == "WAT" and pm == "PS" or e == "MWH": return "Storage"
    if e == "WAT": return "Hydro"
    if e == "WND": return "Wind"
    if e == "SUN": return "Solar"
    return "Oil, biomass & other"
g["group"] = g.apply(group, axis=1)
ORDER = ["Coal", "Natural gas", "Nuclear", "Wind", "Solar", "Hydro", "Storage", "Oil, biomass & other"]
COL = {"Coal": "#333333", "Natural gas": "#f28e2b", "Nuclear": "#c2185b", "Hydro": "#1f5fa8", "Wind": "#5bb5e8",
       "Solar": "#f6c614", "Storage": "#59a14f", "Oil, biomass & other": "#93735f"}
plants = (g.groupby(["Plant ID", "group"])
           .agg(mw=("Nameplate Capacity (MW)", "sum"), lat=("Latitude", "first"), lon=("Longitude", "first"),
                name=("Plant Name", "first"))
           .reset_index())
x, y = TR.transform(plants.lon.values, plants.lat.values)
plants["x"], plants["y"] = x, y
cap = g.groupby("group")["Nameplate Capacity (MW)"].sum() / 1000

# states
states = json.load(open("geo/us-states.json"))["features"]
st_geoms = {f["properties"]["name"]: proj(shape(f["geometry"])) for f in states
            if f["properties"]["name"] not in ("Alaska", "Hawaii", "Puerto Rico")}
land = unary_union(list(st_geoms.values()))

# MISO balancing authority area: EIA/HIFLD-derived zone from Electricity Maps (open source), clipped to land
zone = None
pts = unary_union([Point(a, b).buffer(42000, 8) for a, b in zip(plants.x, plants.y)])
foot = pts.buffer(45000).buffer(-45000).intersection(land)
foot = MultiPolygon([Polygon(p.exterior) for p in getattr(foot, "geoms", [foot]) if isinstance(p, Polygon) and p.area > 2.5e10])

def draw(ax, geom, **kw):
    for poly in getattr(geom, "geoms", [geom]):
        if not isinstance(poly, Polygon): continue
        verts, codes = [], []
        for ring in [poly.exterior, *poly.interiors]:
            c = np.asarray(ring.coords)[:, :2]
            verts += c.tolist(); codes += [Path.MOVETO] + [Path.LINETO] * (len(c) - 2) + [Path.CLOSEPOLY]
        ax.add_patch(PathPatch(Path(verts, codes), **kw))

BG, INK, MUTE = "#f5f2ea", "#1d1d1b", "#77736b"
x0, y0 = TR.transform(-106.5, 28.6); _, y1 = TR.transform(-92, 49.7)
xl0, _ = TR.transform(-107.5, 40); xl1, _ = TR.transform(-80.0, 40)
W_IN, TOP_IN, BOT_IN = 9.0, 1.25, 2.15
map_h = W_IN * 0.96 * (y1 - y0) / (xl1 - xl0)
H_IN = TOP_IN + map_h + BOT_IN
fig = plt.figure(figsize=(W_IN, H_IN), dpi=200, facecolor=BG)
F = lambda inch_from_bottom: inch_from_bottom / H_IN          # inches -> figure fraction
ax = fig.add_axes([0.02, F(BOT_IN), 0.96, F(map_h)], facecolor=BG)
for name, geom in st_geoms.items():
    draw(ax, geom, facecolor="#ebe6da", edgecolor="#c9c2b3", lw=0.6, zorder=1)
draw(ax, foot, facecolor="#dfe9e3", edgecolor="#2e6b4f", lw=1.1, ls=(0, (4, 2)), zorder=2)

# dots: biggest first so small plants stay visible
plants = plants.sort_values("mw", ascending=False)
size = lambda mw: 2.2 + mw * 0.085
ax.scatter(plants.x, plants.y, s=size(plants.mw), c=plants.group.map(COL), alpha=0.82,
           edgecolor="white", linewidth=0.35, zorder=3)

# state labels for states MISO touches
lab_states = {"Minnesota": "MN", "Wisconsin": "WI", "Michigan": "MI", "Iowa": "IA", "Illinois": "IL", "Indiana": "IN",
              "Missouri": "MO", "Arkansas": "AR", "Louisiana": "LA", "Mississippi": "MS", "North Dakota": "ND",
              "South Dakota": "SD", "Montana": "MT", "Texas": "TX", "Kentucky": "KY", "Nebraska": "NE", "Kansas": "KS",
              "Oklahoma": "OK", "Ohio": "OH", "Tennessee": "TN", "Alabama": "AL"}
nudge = {"Michigan": (60000, -120000), "Louisiana": (-60000, 40000), "Texas": (250000, -150000),
         "Montana": (150000, 0), "Kentucky": (60000, -20000), "Indiana": (0, 30000)}
for n, ab in lab_states.items():
    c = st_geoms[n].representative_point()
    dx, dy = nudge.get(n, (0, 0))
    ax.text(c.x + dx, c.y + dy, ab, fontsize=9, color="#a69f90", fontweight="bold", ha="center", va="center",
            zorder=2.5)

ax.set_xlim(xl0, xl1); ax.set_ylim(y0, y1)
ax.set_aspect("equal"); ax.axis("off")

# title
fig.text(0.05, F(H_IN - 0.55), "Where MISO's power comes from", fontsize=23, fontweight="bold", color=INK)
tot = g["Nameplate Capacity (MW)"].sum() / 1000
fig.text(0.05, F(H_IN - 0.88), f"{plants['Plant ID'].nunique():,} operating power plants in the Midcontinent ISO grid, "
         f"{tot:,.0f} GW of nameplate capacity, October 2026", fontsize=11, color="#55524c")
fig.patches.append(plt.Rectangle((0.05, F(H_IN - 1.05)), 0.06, F(0.03), transform=fig.transFigure, color="#a8322d", figure=fig))

# legend: fuel colors with GW, in two rows
rr = fig.canvas.get_renderer(); W = fig.bbox.width
rows = [ORDER[:4], ORDER[4:]]
for i, row in enumerate(rows):
    xx, yy = 0.05, F(1.95 - i * 0.28)
    for k in row:
        fig.patches.append(matplotlib.patches.Ellipse((xx + 0.006, yy), 0.012, F(0.108), transform=fig.transFigure,
                                                      color=COL[k], figure=fig))
        t = fig.text(xx + 0.017, yy, f"{k}  ", fontsize=9.5, color=INK, va="center", fontweight="semibold")
        w1 = t.get_window_extent(rr).width / W
        t2 = fig.text(xx + 0.017 + w1, yy, f"{cap[k]:.1f} GW", fontsize=9.5, color=MUTE, va="center")
        xx += 0.017 + w1 + t2.get_window_extent(rr).width / W + 0.03
# size legend
fig.text(0.05, F(1.3), "Dot area = plant capacity:", fontsize=9, color=INK, fontweight="semibold", va="center")
lx = 0.25
for mw in [50, 500, 1500, 3000]:
    s_pt = size(mw); r_in = np.sqrt(s_pt) / 72 / 2
    fig.patches.append(matplotlib.patches.Ellipse((lx + r_in / 9, F(1.3)), 2 * r_in / 9, F(2 * r_in),
                       transform=fig.transFigure, fc="#b8b2a5", ec="white", lw=0.4, figure=fig))
    fig.text(lx + 2 * r_in / 9 + 0.006, F(1.3), f"{mw:,} MW", fontsize=8.5, color=MUTE, va="center")
    lx += 2 * r_in / 9 + 0.075
# footprint legend
fig.patches.append(plt.Rectangle((0.05, F(0.95)), 0.022, F(0.14), transform=fig.transFigure, fc="#dfe9e3",
                                 ec="#2e6b4f", lw=1, ls=(0, (3, 1.5)), figure=fig))
fig.text(0.078, F(1.02), "Approximate MISO footprint, drawn around the plants that report to MISO",
         fontsize=8.5, color=MUTE, va="center")
note = ("Plants whose balancing authority is MISO in EIA-860M (Preliminary Monthly Electric Generator Inventory), operating "
        "generators as of October 2026. A plant with more than one fuel type gets one dot per type. Storage = batteries "
        "and pumped hydro. Nameplate capacity is the maximum rated output, not what plants generate on average. "
        "The outline is drawn around these plants because the official boundary file omits several MISO member utilities.")
fig.text(0.05, F(0.78), "\n".join(textwrap.wrap(note, 150)), fontsize=7.4, color="#55524c", va="top", linespacing=1.35)
fig.text(0.05, F(0.12), "Data: U.S. EIA Form 860M; state boundaries: U.S. Census.", fontsize=7.4, color=MUTE)
fig.savefig("miso_plant_map_approx.png", facecolor=BG)
print(cap.round(1).to_string(), "\nplants", plants['Plant ID'].nunique())
