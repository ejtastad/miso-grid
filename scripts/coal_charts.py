"""MISO coal fleet: capacity, generation and capacity factor (EIA-923 + EIA-860M)."""
import textwrap, re
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "Fira Sans"})
BG, INK, MUTE, GRID, COAL, LIGHT = "#ffffff", "#1d1d1b", "#6f6a60", "#e9e6df", "#333333", "#b9b4aa"

m = pd.read_pickle("fleet_monthly.pkl")
hrs = m.hours
yr = m.groupby(m.index.year).apply(lambda d: pd.Series({
    "gen_twh": d.gen_mwh.sum() / 1e6, "cf": d.gen_mwh.sum() / (d.cap_mw * d.hours).sum(),
    "cap_gw": d.cap_mw.iloc[-1] / 1000, "n": len(d)}))
partial = yr.index[yr.n < 12]

# ---------- chart 1: three stacked panels ----------
fig = plt.figure(figsize=(8, 8.4), dpi=200, facecolor=BG)
fig.text(0.07, 0.955, "MISO's coal fleet is smaller, and runs about half the time", fontsize=16.5,
         fontweight="bold", color=INK)
fig.text(0.07, 0.925, f"Coal plants in the MISO grid, 2014 – September {m.index[-1].year}", fontsize=10.5, color="#55524c")
panels = [("Operating coal capacity", "GW"), ("Coal generation", "TWh per year"),
          ("Capacity factor", "share of maximum possible output")]
axes = [fig.add_axes([0.08, 0.66 - i * 0.245, 0.86, 0.19], facecolor=BG) for i in range(3)]
x = m.index
# capacity (monthly step)
ax = axes[0]
ax.fill_between(x, m.cap_mw / 1000, step="post", color=COAL, alpha=0.9, lw=0)
ax.set_ylim(0, 75)
ax.annotate(f"{m.cap_mw.iloc[0]/1000:.1f} GW", (x[0], m.cap_mw.iloc[0] / 1000), xytext=(4, 6), textcoords="offset points",
            fontsize=9, color=INK, fontweight="semibold")
ax.annotate(f"{m.cap_mw.iloc[-1]/1000:.1f} GW", (x[-1], m.cap_mw.iloc[-1] / 1000), xytext=(-4, 6), textcoords="offset points",
            fontsize=9, color=INK, fontweight="semibold", ha="right")
# generation (annual bars, partial year lighter)
ax = axes[1]
ys = pd.to_datetime([f"{y}-07-01" for y in yr.index])
cols = [LIGHT if y in partial else COAL for y in yr.index]
ax.bar(ys, yr.gen_twh, width=300, color=cols)
for d, v, y in zip(ys, yr.gen_twh, yr.index):
    ax.text(d, v + 6, f"{v:.0f}" + ("*" if y in partial else ""), ha="center", fontsize=8, color=MUTE)
ax.set_ylim(0, 430)
# capacity factor: monthly thin + annual dots
ax = axes[2]
ax.plot(x, m.cf * 100, color=LIGHT, lw=1)
ax.plot(ys, yr.cf * 100, color=COAL, lw=2, marker="o", ms=5, zorder=3)
for d, v, y in zip(ys, yr.cf * 100, yr.index):
    ax.text(d, v + 6, f"{v:.0f}%" + ("*" if y in partial else ""), ha="center", fontsize=8, color=INK)
ax.set_ylim(0, 100)
ax.text(x[3], 8, "thin line = monthly, dots = full year", fontsize=8, color=MUTE)
for ax, (t, u) in zip(axes, panels):
    ax.set_xlim(pd.Timestamp("2014-01-01"), pd.Timestamp("2027-01-01"))
    for s in ["top", "right", "left"]: ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#bbb")
    ax.tick_params(length=0, colors=MUTE, labelsize=8.5)
    ax.grid(axis="y", color=GRID, lw=0.7); ax.set_axisbelow(True)
    tt = ax.text(0, 1.06, t, transform=ax.transAxes, fontsize=11.5, fontweight="bold", color=INK)
    fig.canvas.draw(); w = tt.get_window_extent(fig.canvas.get_renderer()).width / ax.bbox.width
    ax.text(w + 0.015, 1.06, u, transform=ax.transAxes, fontsize=9, color=MUTE)
axes[2].yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
note = ("Plants whose balancing authority is MISO (EIA-860M, October 2026, operating and retired units). Capacity = net "
        "summer capacity of coal-fired units in service each month. Generation = net generation from coal (EIA-923). "
        "Capacity factor = generation ÷ (capacity × hours). *2026 is January–September only. MISO's southern region "
        "joined in December 2013, so the series starts in 2014.")
fig.text(0.07, 0.085, "\n".join(textwrap.wrap(note, 140)), fontsize=7.3, color="#55524c", va="top", linespacing=1.35)
fig.text(0.07, 0.012, "Data: U.S. EIA Forms 923 and 860M.", fontsize=7.3, color=MUTE)
fig.savefig("miso_coal_fleet.png", facecolor=BG); plt.close(fig)

# ---------- chart 2: each plant in 2025 ----------
p = pd.read_pickle("plant_cf_2025.pkl")
p = p[(p.mw >= 300) & np.isfinite(p.cf)].sort_values("cf")
n = len(p)
fig = plt.figure(figsize=(8, 0.205 * n + 2.4), dpi=200, facecolor=BG)
H = fig.get_figheight()
ax = fig.add_axes([0.40, 1.35 / H, 0.55, (H - 2.35) / H], facecolor=BG)
yy = np.arange(n)
fleet = yr.loc[2025, "cf"] * 100
ax.barh(yy, p.cf * 100, color=[COAL if v * 100 >= fleet else "#8a857b" for v in p.cf], height=0.68)
ax.axvline(fleet, color="#a8322d", lw=1.2, ls=(0, (3, 2)))
ax.text(fleet + 1, n - 0.2, f"Fleet average {fleet:.0f}%", color="#a8322d", fontsize=8.5, va="bottom")
for i, (cfv, mw) in enumerate(zip(p.cf * 100, p.mw)):
    ax.text(cfv + 1, i, f"{cfv:.0f}%", va="center", fontsize=7.8, color=INK)
ax.set_yticks(yy)
ax.set_yticklabels([f"{re.sub(r' [(][A-Z]{2}[)]$', '', nm.replace(' Generating Station', '').replace(' Energy Center', '').replace(' Steam Electric Station', ''))} ({st}) · {mw:,.0f} MW"
                    for nm, st, mw in zip(p.name, p.st, p.mw)], fontsize=7.8, color=INK)
ax.set_xlim(0, 100); ax.set_ylim(-0.6, n + 0.4)
ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
for s in ["top", "right", "left"]: ax.spines[s].set_visible(False)
ax.spines["bottom"].set_color("#bbb")
ax.tick_params(length=0, colors=MUTE, labelsize=8)
ax.grid(axis="x", color=GRID, lw=0.7); ax.set_axisbelow(True)
fig.text(0.04, 1 - 0.45 / H, "How hard each MISO coal plant ran in 2025", fontsize=16, fontweight="bold", color=INK)
fig.text(0.04, 1 - 0.75 / H, f"Capacity factor of the {n} coal plants of 300 MW or more, with their coal capacity",
         fontsize=10, color="#55524c")
fig.text(0.04, 0.62 / H, "\n".join(textwrap.wrap(
    "Capacity factor = 2025 net generation from coal (EIA-923) ÷ (coal net summer capacity × 8,760 hours). Units "
    "in service all of 2025 only. Plants with coal capacity listed under MISO in EIA-860M (October 2026).", 135)),
    fontsize=7.3, color="#55524c", va="top", linespacing=1.35)
fig.text(0.04, 0.12 / H, "Data: U.S. EIA Forms 923 and 860M.", fontsize=7.3, color=MUTE)
fig.savefig("miso_coal_plants_2025.png", facecolor=BG)
print(yr.round(3).to_string()); print(n)
