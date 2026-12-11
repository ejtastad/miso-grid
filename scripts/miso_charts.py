"""MISO generation mix charts (EIA-930): past week (hourly), past 30 days (daily), past year (daily)."""
import textwrap
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from grid_charts import spread_labels

plt.rcParams.update({"font.family": "Fira Sans"})
ORDER = ["Nuclear", "Coal", "Natural gas", "Hydro", "Other", "Wind", "Solar"]
COL = {"Nuclear": "#c2185b", "Coal": "#333333", "Natural gas": "#f28e2b", "Hydro": "#1f5fa8",
       "Other": "#93735f", "Wind": "#76c7f0", "Solar": "#f6c614"}
NOTE = ("Data: U.S. EIA Hourly Electric Grid Monitor (Form EIA-930), MISO balancing authority, EIA-adjusted values. "
        "Covers generators metered by MISO across its 15-state footprint, not rooftop solar. "
        "Other = oil, batteries (discharge), unknown and other sources.")

d = pd.read_pickle("miso_grouped.pkl")
end = d.index.max()                       # last complete hour (23:00 CT)
end_day = end.normalize()


def chart(df, kind, title, sub_period, out, date_fmt, locator):
    gw = df[ORDER] / 1000
    share = df[ORDER].sum() / df[ORDER].sum().sum() * 100
    fig = plt.figure(figsize=(8, 5), dpi=200, facecolor="white")
    ax = fig.add_axes([0.07, 0.17, 0.75, 0.6])
    x = gw.index.tz_localize(None)
    ax.stackplot(x, [gw[c].values for c in ORDER], colors=[COL[c] for c in ORDER],
                 edgecolor="white", linewidth=0.4 if kind == "hourly" else 0.6)
    top = gw.sum(axis=1).max()
    ax.set_xlim(x[0], x[-1]); ax.set_ylim(0, top * 1.06)
    ax.xaxis.set_major_locator(locator); ax.xaxis.set_major_formatter(mdates.DateFormatter(date_fmt))
    for s in ["top", "right", "left"]: ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#bbb")
    ax.tick_params(length=0, colors="#555", labelsize=8.5, pad=5)
    ax.grid(axis="y", color="#e8e8e8", lw=0.6); ax.set_axisbelow(True)
    ax.set_ylabel("Gigawatts (average)" if kind != "hourly" else "Gigawatts", color="#555", fontsize=9)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: "" if v == 0 else f"{v:g}"))
    # right-edge labels at the band midpoints of the final period, text = period share
    lastv = gw.iloc[-24:].mean() if kind == "hourly" else gw.iloc[-3:].mean()
    cum = np.cumsum([lastv[c] for c in ORDER]); mids = cum - np.array([lastv[c] for c in ORDER]) / 2
    pos = spread_labels(list(mids), top * 0.075, top * 0.03, top * 1.04)
    for c, m, p in zip(ORDER, mids, pos):
        ax.annotate(f"{c} {share[c]:.0f}%", xy=(x[-1], m), xytext=(1.012, p), textcoords=("axes fraction", "data"),
                    fontsize=9, color="#222", va="center", annotation_clip=False,
                    arrowprops=dict(arrowstyle="-", color="#999", lw=0.6, shrinkA=0, shrinkB=0))
    fig.text(0.07, 0.92, title, fontsize=17, fontweight="bold", color="#111")
    ranked = share.sort_values(ascending=False)
    fig.text(0.07, 0.868, sub_period, fontsize=10.5, color="#444")
    fig.text(0.07, 0.823, "Share of generation over the period (labeled at right): " +
             ", ".join(f"{k.lower() if k != 'Natural gas' else 'gas'} {v:.0f}%" for k, v in ranked.items() if v >= 1),
             fontsize=8.8, color="#666")
    fig.text(0.07, 0.025, "\n".join(textwrap.wrap(NOTE, 135)), fontsize=7.2, color="#777", va="bottom", linespacing=1.3)
    fig.savefig(out, facecolor="white"); plt.close(fig)
    return share


def fmt(ts): return f"{ts:%b} {ts.day}, {ts:%Y}"


# past week: hourly
wk = d[d.index > end - pd.Timedelta(days=7)]
s1 = chart(wk, "hourly", "MISO power generation: the past week",
           f"Hourly, {wk.index[0]:%b} {wk.index[0].day} – {fmt(end)} (Central time)", "miso_week.png", "%a %b %-d",
           mdates.DayLocator())
# past 30 days: daily average
daily = d[d.columns.drop("Demand")].resample("D").mean()
daily = daily[daily.index <= end_day]
mo = daily.iloc[-30:]
s2 = chart(mo, "daily", "MISO power generation: the past 30 days",
           f"Daily average, {mo.index[0]:%b} {mo.index[0].day} – {fmt(mo.index[-1])}", "miso_month.png", "%b %-d",
           mdates.DayLocator(bymonthday=[1, 8, 15, 22]))
yr = daily.iloc[-365:]
s3 = chart(yr, "daily", "MISO power generation: the past year",
           f"Daily average, {fmt(yr.index[0])} – {fmt(yr.index[-1])}", "miso_year.png", "%b",
           mdates.MonthLocator())
print(pd.DataFrame({"week": s1, "month": s2, "year": s3}).round(1))
