"""Electricity price vs wind+solar share, 2x2 small multiples by sector, OLS fit with 95% CI."""
import numpy as np, pandas as pd
from scipy import stats
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

plt.rcParams.update({"font.family": "Fira Sans"})
d = pd.read_csv("price_change_2010_2025.csv", index_col=0)
d["ws"] = d["dws"]
BG, INK, MUTE, GRID = "#f5f2ea", "#1d1d1b", "#77736b", "#e2ddd1"
DOT, LINE, BAND, RED = "#2a7fb8", "#a8322d", "#a8322d", "#a8322d"
SECTORS = ["Residential", "Commercial", "Industrial", "All sectors"]
LABEL = ["CA", "MA", "RI", "ME", "NV", "TX", "IA", "SD", "NM", "WV", "ND", "WA", "OK"]
# label offsets in points (dx, dy, ha)
OFF = {"HI": (6, 0, "left"), "AK": (6, -5, "left"), "CA": (6, 0, "left"), "MA": (6, 0, "left"),
       "CT": (6, 5, "left"), "IA": (0, 10, "center"), "SD": (0, -10, "center"), "NM": (0, -10, "center"),
       "KS": (0, 10, "center"), "TX": (0, -10, "center"), "ND": (0, -10, "center")}

fig = plt.figure(figsize=(9, 9.8), dpi=200, facecolor=BG)
fig.text(0.07, 0.952, "Did adding wind and solar raise electricity prices?", fontsize=19,
         fontweight="bold", color=INK)
fig.text(0.07, 0.921, "Change in wind + solar share vs. inflation-adjusted change in average retail price, "
         "50 states, 2010 → 2025", fontsize=11, color="#55524c")
fig.patches.append(plt.Rectangle((0.07, 0.906), 0.06, 0.003, transform=fig.transFigure, color=RED, figure=fig))

ymax = 42
xs = np.linspace(0, 52, 100)
for k, sec in enumerate(SECTORS):
    r_, c_ = divmod(k, 2)
    ax = fig.add_axes([0.07 + c_ * 0.46, 0.53 - r_ * 0.375, 0.40, 0.3], facecolor=BG)
    x, y = d.ws.values, d[sec].values
    fit = stats.linregress(x, y)
    # 95% confidence band for the mean
    n = len(x); yhat = fit.intercept + fit.slope * xs
    s_err = np.sqrt(np.sum((y - (fit.intercept + fit.slope * x)) ** 2) / (n - 2))
    ci = stats.t.ppf(0.975, n - 2) * s_err * np.sqrt(1 / n + (xs - x.mean()) ** 2 / np.sum((x - x.mean()) ** 2))
    ax.fill_between(xs, yhat - ci, yhat + ci, color=BAND, alpha=0.12, lw=0, zorder=1)
    ax.plot(xs, yhat, color=LINE, lw=2, zorder=2)
    ax.scatter(x, y, s=34, color=DOT, edgecolor=BG, lw=1, zorder=3, alpha=0.9)
    ax.set_xlim(0, 52); ax.set_ylim(-42, 76)
    fig.canvas.draw(); rr = fig.canvas.get_renderer()
    from matplotlib.transforms import Bbox
    pts = ax.transData.transform(np.c_[x, y])
    taken = [Bbox.from_bounds(px_ - 10, py_ - 10, 20, 20) for px_, py_ in pts]
    for st in LABEL:
        X, Y = d.loc[st, "ws"], d.loc[st, sec]
        for dx, dy, ha, va in [(6, 0, "left", "center"), (-6, 0, "right", "center"), (0, 8, "center", "bottom"),
                               (0, -8, "center", "top"), (6, 7, "left", "bottom"), (-6, 7, "right", "bottom"),
                               (6, -7, "left", "top"), (-6, -7, "right", "top")]:
            t = ax.annotate(st, (X, Y), xytext=(dx, dy), textcoords="offset points", ha=ha, va=va,
                            fontsize=7.5, color="#444", fontweight="semibold", zorder=4)
            t.update_positions(rr)
            bb = matplotlib.text.Text.get_window_extent(t, rr).padded(1.5)
            own = ax.transData.transform((X, Y))
            clash = any(bb.overlaps(o) for o in taken
                        if not (abs((o.x0 + o.x1) / 2 - own[0]) < 0.5 and abs((o.y0 + o.y1) / 2 - own[1]) < 0.5))
            if not clash: taken.append(bb); break
            t.remove()
        else:
            t = ax.annotate(st, (X, Y), xytext=(6, 0), textcoords="offset points", ha="left", va="center",
                            fontsize=7.5, color="#444", fontweight="semibold", zorder=4)
            print("forced", sec, st)
    ax.set_xticks(range(0, 51, 10)); ax.set_xticklabels([f"+{v}" if v else "0" for v in range(0, 51, 10)])
    ax.set_yticks(range(-40, 41, 20)); ax.set_yticklabels([f"{v:+d}%" if v else "0%" for v in range(-40, 41, 20)])
    ax.axhline(0, color="#6f6a60", lw=1, zorder=1.5)
    for s in ["top", "right", "left"]: ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#b9b3a6")
    ax.tick_params(length=0, colors=MUTE, labelsize=8.5, pad=4)
    ax.grid(axis="y", color=GRID, lw=0.7); ax.set_axisbelow(True)
    ax.text(0, 76 + 4, sec, fontsize=13, fontweight="bold", color=INK, va="bottom")
    # stats
    sub = d.drop(["HI", "AK"]); f2 = stats.linregress(sub.ws, sub[sec])
    sig = "not significant" if fit.pvalue >= 0.05 else "significant"
    txt = (f"r = {fit.rvalue:+.2f}   R² = {fit.rvalue**2:.2f}   p = {fit.pvalue:.2f} ({sig})\n"
           f"Slope: {fit.slope*10:+.1f}% price per +10 pts wind+solar\n"
           f"Without HI & AK: r = {f2.rvalue:+.2f}, slope {f2.slope*10:+.1f}%")
    ax.text(51.5, 74.5, txt, ha="right", va="top", fontsize=7.6, color="#3b3934", linespacing=1.4,
            bbox=dict(boxstyle="round,pad=0.45", fc=BG, ec="#d6d1c6", lw=0.7))

fig.text(0.07, 0.112, "Change in wind + solar share of in-state generation, 2010 → 2025 (percentage points) →", fontsize=9.5, color=INK, fontweight="semibold")
import textwrap
note = ("Each dot is a state. Price = revenue ÷ kWh sold to ultimate customers (EIA-861), adjusted to 2025 dollars "
        "with CPI-U (×1.48). Comparing each state with itself removes fixed regional differences such as geography "
        "and fuel access. Red line = least-squares fit; shaded band = 95% confidence interval. Wind and solar growth "
        "explains no more than 2% of the variation in price change and no slope is statistically significant: states "
        "that added the most wind and solar saw price changes much like states that added little. Correlation, not cause.")
fig.text(0.07, 0.093, "\n".join(textwrap.wrap(note, 150)), fontsize=7.6, color="#55524c", va="top", linespacing=1.35)
fig.text(0.07, 0.012, "Data: U.S. EIA, Sales to Ultimate Customers (EIA-861) and Net Generation by State (EIA-923); BLS CPI-U.",
         fontsize=7.6, color=MUTE)
fig.savefig("price_change_vs_windsolar_2010_2025.png", facecolor=BG)
print("ok")
