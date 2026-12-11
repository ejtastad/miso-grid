"""MISO day-ahead hub prices vs wind share, hourly 2023-2026, with controls."""
import textwrap
import numpy as np, pandas as pd
import statsmodels.formula.api as smf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "Fira Sans"})
BG, INK, MUTE, GRID, WIND, RED = "#ffffff", "#1d1d1b", "#6f6a60", "#e9e6df", "#2a8fcf", "#a8322d"
df = pd.read_pickle("hourly_panel.pkl")
F = "Y ~ wind_share + solar_share + ld + lg + C(hour) + C(month) + C(year)"
eff = lambda x: (np.exp(x * 10) - 1) * 100

m = smf.ols(F.replace("Y", "lp"), df).fit(cov_type="cluster", cov_kwds={"groups": df.day})
b, se = m.params.wind_share, m.bse.wind_share
E, LO, HI = eff(b), eff(b - 1.96 * se), eff(b + 1.96 * se)
NAMES = {"MINN.HUB": "Minnesota", "ILLINOIS.HUB": "Illinois", "MICHIGAN.HUB": "Michigan", "INDIANA.HUB": "Indiana",
         "ARKANSAS.HUB": "Arkansas", "MS.HUB": "Mississippi", "LOUISIANA.HUB": "Louisiana", "TEXAS.HUB": "Texas"}
hub = []
for c, nm in NAMES.items():
    d2 = df[df[c] > 0].copy(); d2["lh"] = np.log(d2[c])
    mm = smf.ols(F.replace("Y", "lh"), d2).fit(cov_type="cluster", cov_kwds={"groups": d2.day})
    hub.append((nm, eff(mm.params.wind_share), eff(mm.params.wind_share - 1.96 * mm.bse.wind_share),
                eff(mm.params.wind_share + 1.96 * mm.bse.wind_share)))
hub = pd.DataFrame(hub, columns=["hub", "e", "lo", "hi"]).sort_values("e")

q = pd.qcut(df.wind_share, 5)
g = df.groupby(q, observed=True).agg(price=("price", "median"), lo=("wind_share", "min"), hi=("wind_share", "max"),
                                     dem=("demand", "median"))

fig = plt.figure(figsize=(8, 9.2), dpi=200, facecolor=BG)
fig.text(0.07, 0.957, "Windier hours, cheaper power across MISO", fontsize=19, fontweight="bold", color=INK)
fig.text(0.07, 0.928, f"MISO day-ahead hub prices vs. MISO's wind share, every hour from "
         f"{df.date.min():%b %Y} to {df.date.max():%b %Y} ({len(df):,} hours)", fontsize=10.3, color="#55524c")
fig.text(0.07, 0.885, f"Each +10 points of wind share: prices {abs(E):.0f}% lower", fontsize=14, color=RED, fontweight="bold")
fig.text(0.07, 0.862, f"95% range {abs(HI):.1f}–{abs(LO):.1f}%, holding gas price, demand, solar, hour of day, month and year constant",
         fontsize=9.5, color="#55524c")

# panel 1: median price by wind quintile
ax = fig.add_axes([0.09, 0.56, 0.86, 0.22], facecolor=BG)
xx = np.arange(len(g))
ax.bar(xx, g.price, width=0.62, color=WIND)
for i, r in enumerate(g.itertuples()):
    ax.text(i, r.price + 0.8, f"${r.price:.0f}", ha="center", fontsize=9.5, color=INK, fontweight="semibold")
ax.set_xticks(xx)
ax.set_xticklabels([f"{r.lo:.0f}–{r.hi:.0f}% wind\ndemand {r.dem:.0f} GW" for r in g.itertuples()], fontsize=8.3)
ax.set_ylim(0, g.price.max() * 1.25)
ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"${v:.0f}"))
ax.text(0, 1.1, "Median price per MWh, hours grouped from calmest to windiest", transform=ax.transAxes,
        fontsize=11.5, fontweight="bold", color=INK)
ax.text(0, 1.02, "Windy hours also tend to have lower demand, which is why the model above holds demand constant",
        transform=ax.transAxes, fontsize=8.5, color=MUTE)

# panel 2: effect by hub
ax2 = fig.add_axes([0.2, 0.16, 0.75, 0.29], facecolor=BG)
yy = np.arange(len(hub))
ax2.barh(yy, -hub.e, color=WIND, height=0.6)
ax2.errorbar(-hub.e, yy, xerr=[(-hub.e) - (-hub.hi), (-hub.lo) - (-hub.e)], fmt="none", ecolor=INK, elinewidth=1, capsize=3)
for i, r in enumerate(hub.itertuples()):
    ax2.text(-r.lo + 0.8, i, f"{abs(r.e):.0f}%", va="center", fontsize=9, color=INK, fontweight="semibold")
ax2.set_yticks(yy); ax2.set_yticklabels(hub.hub, fontsize=9.5, color=INK)
ax2.invert_yaxis()
ax2.set_xlim(0, max(-hub.lo) * 1.18)
ax2.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
ax2.text(-0.15, 1.1, "Price drop per +10 points of wind share, by trading hub", transform=ax2.transAxes,
         fontsize=11.5, fontweight="bold", color=INK)
ax2.text(-0.15, 1.03, "Largest near the wind farms in the north; small in the gas-heavy south. Lines show 95% ranges.",
         transform=ax2.transAxes, fontsize=8.5, color=MUTE)
for a in (ax, ax2):
    for s in ["top", "right", "left"]: a.spines[s].set_visible(False)
    a.spines["bottom"].set_color("#bbb"); a.tick_params(length=0, colors=MUTE, labelsize=8.5)
ax.grid(axis="y", color=GRID, lw=0.7); ax.set_axisbelow(True)
ax2.grid(axis="x", color=GRID, lw=0.7); ax2.set_axisbelow(True)

note = ("Price = MISO day-ahead ex-post LMP, average of its 8 trading hubs (MISO market reports). Wind and solar share = share of "
        "MISO generation in that hour (EIA-930). Gas = Henry Hub daily spot (EIA). Model: log(price) on wind share, solar share, "
        "log(demand), log(gas price), and hour-of-day, month and year effects; standard errors clustered by day; "
        f"R² = {m.rsquared:.2f}. Day-ahead prices are set from forecasts, so actual wind slightly understates the link. "
        "Daily price files before 2023 are not posted. Correlation, not proof of cause.")
fig.text(0.07, 0.095, "\n".join(textwrap.wrap(note, 142)), fontsize=7.2, color="#55524c", va="top", linespacing=1.35)
fig.text(0.07, 0.012, "Data: MISO market reports; U.S. EIA Hourly Electric Grid Monitor (EIA-930) and Henry Hub spot price.",
         fontsize=7.2, color=MUTE)
fig.savefig("miso_price_vs_wind.png", facecolor=BG)
print(E, LO, HI, m.rsquared); print(hub.round(1)); print(g.round(1))
