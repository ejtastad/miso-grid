"""Quad chart: renewable share vs total generation, one point per state (latest year)."""
import sys
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mt
from adjustText import adjust_text
from grid_charts import COLORS, STATE_NAMES

plt.rcParams.update({"font.family": "Fira Sans"})
d = pd.read_csv(sys.argv[1], index_col=0)
out = sys.argv[2]
year = sys.argv[3] if len(sys.argv) > 3 else "2025"
us_ren = d.loc["US", "ren"]
s = d.drop(["US", "DC"], errors="ignore")
x_mid = float(np.median(s.twh))
y_mid = d.loc["US", "ci"]

T = lambda v: -np.asarray(v, float)  # carbon axis, inverted so cleaner is up
YB, YT = -790, -30  # axis limits in plotted units
BG, INK, MUTE, RULE = "#f5f2ea", "#1d1d1b", "#77736b", "#3a3a38"
GREEN, RED = "#2e6b4f", "#a8322d"

fig = plt.figure(figsize=(9, 11.4), dpi=200, facecolor=BG)
ax = fig.add_axes([0.07, 0.165, 0.86, 0.68], facecolor=BG)
ax.set_xscale("log")
x0, x1 = 1.4, 1400
ax.set_xlim(x0, x1); ax.set_ylim(YB, YT); ax.set_clip_on(False)
for sp in ax.spines.values(): sp.set_visible(False)
ax.set_xticks([]); ax.set_yticks([])
ax.minorticks_off()

# quadrant cross-hairs at (median TWh, US renewable share)
ax.axhline(T(y_mid), color=RULE, lw=1.1, zorder=1)
ax.axvline(x_mid, color=RULE, lw=1.1, zorder=1)
ax.axhline(YB, color="#b9b3a6", lw=0.8, zorder=1)
avoid = []
for v in [2, 5, 10, 20, 50, 100, 200, 500, 1000]:
    ax.plot([v, v], [T(y_mid) - 6, T(y_mid) + 6], color=RULE, lw=0.8)
    ax.plot([v, v], [YB, YB + 8], color="#b9b3a6", lw=0.8)
    avoid.append(ax.text(v, YB - 6, f"{v:,}" + (" TWh" if v == 1000 else ""), ha="center", va="top", fontsize=7.5, color=MUTE, clip_on=False))

for v in [100, 200, 300, 500, 600, 700]:
    ax.plot([x_mid / 1.04, x_mid * 1.04], [T(v), T(v)], color=RULE, lw=0.8)
    avoid.append(ax.text(x_mid / 1.07, T(v), f"{v}", ha="right", va="center", fontsize=7.5, color=MUTE))

# axis direction labels (placed in empty zones)
kwd = dict(fontsize=12, fontweight="bold", color=INK, va="center")
avoid.append(ax.text(x_mid * 1.07, YT - 14, "↑ Lower carbon", **kwd))
avoid.append(ax.text(x_mid * 1.07, YB + 26, "↓ Higher carbon", **kwd))
avoid.append(ax.text(x0 * 1.03, T(y_mid) - 40, "← Less electricity\ngenerated", fontsize=11.5,
             fontweight="bold", color=RED, va="top", linespacing=1.1))
avoid.append(ax.text(x1 / 1.03, T(y_mid) - 40, "More electricity\ngenerated →", fontsize=11.5,
             fontweight="bold", color=GREEN, va="top", ha="right", linespacing=1.1))

# points: colored by the state's single largest source
xs, ys = [], []
for st, r in s.iterrows():
    ax.scatter(r.twh, T(r.ci), s=70, color=COLORS[r["top"]], edgecolor=BG, linewidth=1.2, zorder=3)
    xs.append(r.twh); ys.append(T(r.ci))

# label placer: try positions around each dot, keep the first that hits nothing
fig.canvas.draw(); rr = fig.canvas.get_renderer()
inv = ax.transData.inverted()
px = ax.transData.transform(np.c_[xs, ys])
from matplotlib.transforms import Bbox
taken = [matplotlib.text.Text.get_window_extent(t, rr).padded(3) for t in avoid]
taken += [Bbox.from_bounds(x - 13, y - 13, 26, 26) for x, y in px]
frame = ax.get_window_extent()
cx_, cy_ = ax.transData.transform((x_mid, T(y_mid)))
taken += [Bbox.from_bounds(cx_ - 2, frame.y0, 4, frame.height), Bbox.from_bounds(frame.x0, cy_ - 2, frame.width, 4)]
# fixed label spots (pixel offset from dot to label anchor, alignment) for the tight 4-state cluster
PIN = {}
def hits(bb):
    if bb.x0 < frame.x0 or bb.x1 > frame.x1 + 40 or bb.y0 < frame.y0 or bb.y1 > frame.y1: return 1e9
    return sum(max(0, min(bb.x1, o.x1) - max(bb.x0, o.x0)) * max(0, min(bb.y1, o.y1) - max(bb.y0, o.y0))
               for o in taken)
dirs = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1),
        (0.5, 1), (-0.5, 1), (0.5, -1), (-0.5, -1)]
crowd = [-sum(np.hypot(*(px[i] - px[j])) < 90 for j in range(len(px))) for i in range(len(px))]
leaders = []
def crosses(a, b, c, d):
    o = lambda p, q, r: np.sign((q[0]-p[0])*(r[1]-p[1]) - (q[1]-p[1])*(r[0]-p[0]))
    return o(a, b, c) != o(a, b, d) and o(c, d, a) != o(c, d, b)
order = [list(s.index).index(k) for k in PIN] + [i for i in np.argsort(crowd, kind="stable") if s.index[i] not in PIN]
for i in order:
    st = s.index[i]; x, y = px[i]
    t = ax.text(0, 0, STATE_NAMES[st], fontsize=8.3, fontweight="semibold", color=INK, zorder=4)
    w = t.get_window_extent(rr).width; h = t.get_window_extent(rr).height
    best = None
    if st in PIN:
        dx, dy, ha = PIN[st]
        bx = x + dx - (w if ha == "right" else 0)
        best = (0, Bbox.from_bounds(bx, y + dy - h / 2, w, h), 9)
    for ring in ([] if st in PIN else [1, 1.9, 2.8, 3.8, 5]):
        for dx, dy in dirs:
            ox, oy = dx * (12 + 4 * (ring - 1)) * ring, dy * 13 * ring
            cx = x + ox + (0 if dx > 0 else -w if dx < 0 else -w / 2)
            cy = y + oy - h / 2
            bb = Bbox.from_bounds(cx, cy, w, h)
            own = Bbox.from_bounds(x - 13, y - 13, 26, 26)
            score = hits(bb.padded(2))
            # don't count the label's own dot as a collision
            score -= max(0, min(bb.x1+2, own.x1) - max(bb.x0-2, own.x0)) * max(0, min(bb.y1+2, own.y1) - max(bb.y0-2, own.y0))
            if ring > 1:  # penalize leaders that cross dots, labels or other leaders
                ex = min(max(x, bb.x0), bb.x1); ey = min(max(y, bb.y0), bb.y1)
                for f in np.linspace(0.15, 0.95, 9):
                    sx, sy = x + (ex - x) * f, y + (ey - y) * f
                    if any(o.x0 < sx < o.x1 and o.y0 < sy < o.y1 for o in taken): score += 400
                for (p, q) in leaders:
                    if crosses((x, y), (ex, ey), p, q): score += 3000
                score += 30 * ring
            if best is None or score < best[0]: best = (score, bb, ring)
            if score == 0: break
        if best[0] == 0: break
    if best[0] > 0:  # nothing clean nearby: take the cheapest option found at any ring
        pass
    _, bb, ring = best
    tx, ty = inv.transform((bb.x0, bb.y0))
    t.set_position((tx, ty)); t.set_va("bottom"); t.set_ha("left")
    taken.append(bb.padded(2))
    if ring > 1:  # leader line from dot to nearest edge of the label
        ex = min(max(x, bb.x0), bb.x1); ey = min(max(y, bb.y0), bb.y1)
        lx, ly = inv.transform([(x, y), (ex, ey)]).T
        ax.plot(lx, ly, color="#9a958b", lw=0.5, zorder=2)
        leaders.append(((x, y), (ex, ey)))

# corner quadrant labels
kw = dict(fontsize=7.8, fontweight="bold", color=MUTE)
fig.text(0.07, 0.858, "CLEAN · SMALL GRID", **kw)
fig.text(0.93, 0.858, "CLEAN · BIG GRID", ha="right", **kw)
ax.text(0.0, 0.035, "CARBON-HEAVY · SMALL GRID", transform=ax.transAxes, **kw)
ax.text(1.0, 0.035, "CARBON-HEAVY · BIG GRID", transform=ax.transAxes, ha="right", **kw)

# title block
fig.text(0.07, 0.95, "How clean is each state's electricity?", fontsize=25, fontweight="bold", color=INK)
fig.text(0.07, 0.917, f"All 50 states by lifecycle carbon intensity (gCO₂e per kWh) and total electricity generated, {year}",
         fontsize=11.5, color="#55524c")
fig.patches.append(plt.Rectangle((0.07, 0.903), 0.06, 0.003, transform=fig.transFigure,
                                 color=RED, figure=fig))

# legend: dot color = largest single source
r = fig.canvas.get_renderer(); W = fig.bbox.width
used = [g for g in COLORS if g in set(s["top"])]
x = 0.07; y = 0.122
t = fig.text(x, y, "Dot color = state's largest single source:", fontsize=8.5, color=INK,
             fontweight="semibold", va="center")
x += t.get_window_extent(r).width / W + 0.015
for g in used:
    fig.patches.append(matplotlib.patches.Ellipse((x + 0.005, y), 0.011, 0.0103,
                       transform=fig.transFigure, color=COLORS[g], figure=fig))
    t = fig.text(x + 0.014, y, g, fontsize=8.5, color="#444", va="center")
    x += 0.014 + t.get_window_extent(r).width / W + 0.016

fig.lines.append(plt.Line2D([0.07, 0.93], [0.1, 0.1], transform=fig.transFigure, color="#d6d1c6", lw=0.8))
import textwrap
note = (f"Carbon intensity = each state's generation mix weighted by median lifecycle emissions per source (gCO\u2082e/kWh): "
        f"coal 820, natural gas 490, biomass 230, solar 48, geothermal 38, hydro 24, nuclear 12, wind 11 (IPCC AR5, Annex III); "
        f"oil & other fossil 840 (NREL 2021). Lifecycle values include building, fuel supply and operation, using typical plant efficiency. "
        f"Lines cross at the U.S. average ({y_mid:.0f} g/kWh) and the median state's generation ({x_mid:.0f} TWh). "
        f"Generation axis is logarithmic.")
fig.text(0.07, 0.092, "\n".join(textwrap.wrap(note, 150)), fontsize=7.6, color="#55524c", va="top", linespacing=1.35)
fig.text(0.07, 0.012, "Data: U.S. EIA, Net Generation by State by Energy Source (EIA-906/920/923), "
         "total electric power industry.", fontsize=7.6, color=MUTE)
fig.savefig(out, facecolor=BG)
print("saved", out)
