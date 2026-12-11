"""State electricity-mix charts from EIA 'annual_generation_state.xlsx'.

Usage: python3 grid_charts.py <xlsx> <outdir> [STATE ...]   (default: IA)
"""
import sys, os
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker
from matplotlib import font_manager

FONT = "Fira Sans"
plt.rcParams.update({"font.family": FONT, "font.size": 11})

STATE_NAMES = dict(AL="Alabama", AK="Alaska", AZ="Arizona", AR="Arkansas", CA="California", CO="Colorado",
    CT="Connecticut", DE="Delaware", DC="the District of Columbia", FL="Florida", GA="Georgia", HI="Hawaii",
    ID="Idaho", IL="Illinois", IN="Indiana", IA="Iowa", KS="Kansas", KY="Kentucky", LA="Louisiana",
    ME="Maine", MD="Maryland", MA="Massachusetts", MI="Michigan", MN="Minnesota", MS="Mississippi",
    MO="Missouri", MT="Montana", NE="Nebraska", NV="Nevada", NH="New Hampshire", NJ="New Jersey",
    NM="New Mexico", NY="New York", NC="North Carolina", ND="North Dakota", OH="Ohio", OK="Oklahoma",
    OR="Oregon", PA="Pennsylvania", RI="Rhode Island", SC="South Carolina", SD="South Dakota",
    TN="Tennessee", TX="Texas", UT="Utah", VT="Vermont", VA="Virginia", WA="Washington",
    WV="West Virginia", WI="Wisconsin", WY="Wyoming", US="the United States")

# EIA energy source -> display group. Pumped storage is a net consumer (storage), so it's excluded.
GROUP_OF = {
    "Coal": "Coal",
    "Petroleum": "Oil & other fossil", "Other Gases": "Oil & other fossil", "Other": "Oil & other fossil",
    "Natural Gas": "Natural gas",
    "Nuclear": "Nuclear",
    "Hydroelectric Conventional": "Hydro",
    "Wood and Wood Derived Fuels": "Biomass & geothermal", "Other Biomass": "Biomass & geothermal",
    "Geothermal": "Biomass & geothermal",
    "Wind": "Wind",
    "Solar Thermal and Photovoltaic": "Solar",
}
# Stack order bottom->top; colors validated for CVD separation between neighbours.
GROUPS = ["Coal", "Oil & other fossil", "Natural gas", "Nuclear", "Hydro",
          "Biomass & geothermal", "Wind", "Solar"]
COLORS = dict(zip(GROUPS, ["#333333", "#93735f", "#f28e2b", "#c2185b", "#1f5fa8",
                           "#59a14f", "#76c7f0", "#f6c614"]))
CLASS_OF = {"Coal": "Fossil", "Oil & other fossil": "Fossil", "Natural gas": "Fossil", "Nuclear": "Nuclear",
            "Hydro": "Renewable", "Biomass & geothermal": "Renewable", "Wind": "Renewable", "Solar": "Renewable"}
SOURCE_NOTE = ("Source: U.S. EIA, Net Generation by State by Energy Source (EIA-906/920/923), "
               "total electric power industry. Shares of in-state generation; pumped storage excluded.")


def load(path):
    df = pd.read_excel(path, header=1)
    df.columns = ["year", "state", "producer", "source", "mwh"]
    df["state"] = df["state"].astype(str).str.strip().str.upper().replace({"US-TOTAL": "US"})
    df = df[(df.producer == "Total Electric Power Industry") & (df.state != "")]
    df = df[df.source.isin(GROUP_OF)]
    df["group"] = df.source.map(GROUP_OF)
    df["mwh"] = pd.to_numeric(df.mwh, errors="coerce").fillna(0).clip(lower=0)
    return df


def state_table(df, st):
    t = (df[df.state == st].pivot_table(index="year", columns="group", values="mwh", aggfunc="sum")
         .reindex(columns=GROUPS).fillna(0))
    return t  # MWh


def spread_labels(ys, min_gap, lo=0, hi=100):
    """Place labels as near their targets as possible with at least min_gap between them."""
    ys = np.array(ys, float); n = len(ys)
    if n == 0: return ys
    min_gap = min(min_gap, (hi - lo) / max(n - 1, 1))
    order = np.argsort(ys); y = np.clip(ys[order], lo, hi)
    for i in range(1, n):                      # push up
        y[i] = max(y[i], y[i - 1] + min_gap)
    if y[-1] > hi:                             # push back down from the top
        y[-1] = hi
        for i in range(n - 2, -1, -1):
            y[i] = min(y[i], y[i + 1] - min_gap)
    out = np.empty_like(y); out[order] = y
    return out


ISSUES = []
def qa(fig, tag):
    """Flag overlapping or off-canvas text."""
    fig.canvas.draw(); r = fig.canvas.get_renderer(); fb = fig.bbox
    texts = [t for t in fig.findobj(matplotlib.text.Text) if t.get_visible() and t.get_text().strip()]
    boxes = [(t.get_text()[:40], matplotlib.text.Text.get_window_extent(t, r)) for t in texts]
    for n, b in boxes:
        if b.x0 < 0 or b.x1 > fb.width or b.y0 < 0 or b.y1 > fb.height:
            ISSUES.append(f"{tag}: off-canvas '{n}'")
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            if boxes[i][1].overlaps(boxes[j][1]):
                ISSUES.append(f"{tag}: overlap '{boxes[i][0]}' / '{boxes[j][0]}'")


def fmt_pct(v):
    return f"{v:.0f}%" if v >= 1 or v == 0 else "<1%"


def footer(fig, text, color, x=0.07):
    import textwrap
    fig.text(x, 0.025, "\n".join(textwrap.wrap(text, 120)), fontsize=7.5, color=color,
             ha="left", va="bottom", linespacing=1.3)


def legend_row(fig, items, y, color_of, ink, x=0.07, fs=8.5):
    """Horizontal legend measured with the renderer so gaps are even."""
    r = fig.canvas.get_renderer(); W = fig.bbox.width
    for g in items:
        fig.patches.append(plt.Rectangle((x, y - 0.01), 0.012, 0.02, transform=fig.transFigure,
                                         color=color_of[g], figure=fig))
        t = fig.text(x + 0.017, y, g, fontsize=fs, color=ink, va="center")
        x += 0.017 + t.get_window_extent(r).width / W + 0.022


# --------------------------------------------------------------------------- Style A
def style_a(t, st, out):
    """Editorial light: 100% stacked area, all 8 sources, direct labels on the right."""
    share = t.div(t.sum(axis=1), axis=0) * 100
    yrs = share.index.values
    present = [g for g in GROUPS if share[g].max() >= 0.5]
    fig = plt.figure(figsize=(8, 5), dpi=200, facecolor="white")
    ax = fig.add_axes([0.07, 0.15, 0.68, 0.62])
    ys = [share[g].values for g in present]
    ax.stackplot(yrs, ys, colors=[COLORS[g] for g in present], edgecolor="white", linewidth=0.8)
    ax.set_xlim(yrs[0], yrs[-1]); ax.set_ylim(0, 100)
    ax.set_yticks(range(0, 101, 25)); ax.set_yticklabels([""] + [f"{v}%" for v in range(25, 101, 25)])
    ax.set_xticks([y for y in yrs if y % 5 == 0])
    for s in ax.spines.values(): s.set_visible(False)
    ax.tick_params(length=0, colors="#555", labelsize=9, pad=6)
    ax.grid(axis="y", color="white", linewidth=0.6, alpha=0.6)
    # right-edge labels for latest year
    last = share.iloc[-1]
    cum = np.cumsum([last[g] for g in present])
    mids = cum - np.array([last[g] for g in present]) / 2
    keep = [(g, m) for g, m in zip(present, mids) if last[g] >= 0.5]
    pos = spread_labels([m for _, m in keep], 6.5, 3, 97)
    for (g, m), p in zip(keep, pos):
        ax.annotate(f"{g} {fmt_pct(last[g])}", xy=(yrs[-1], m), xytext=(yrs[-1] + 0.9, p),
                    fontsize=9, color="#222", va="center", annotation_clip=False,
                    arrowprops=dict(arrowstyle="-", color="#999", lw=0.6, shrinkA=0, shrinkB=0))
    name = STATE_NAMES.get(st, st)
    first = share.iloc[0]
    top0 = first.idxmax(); top1 = last.idxmax()
    fig.text(0.07, 0.92, ("U.S." if st == "US" else name[0].upper()+name[1:] + "'s") + f" electricity by source, {yrs[0]}–{yrs[-1]}",
             fontsize=17, fontweight="bold", color="#111")
    if top0 != top1:
        sub = (f"{top0} fell from {fmt_pct(first[top0])} to {fmt_pct(last[top0])}; "
               f"{top1.lower()} rose from {fmt_pct(first[top1])} to {fmt_pct(last[top1])}.")
    else:
        sub = f"{top1} is still the largest source: {fmt_pct(first[top1])} in {yrs[0]}, {fmt_pct(last[top1])} in {yrs[-1]}."
    fig.text(0.07, 0.86, sub, fontsize=11, color="#444")
    # legend row
    legend_row(fig, present, 0.815, COLORS, "#333")
    footer(fig, SOURCE_NOTE, "#777")
    qa(fig, out); fig.savefig(out, facecolor="white"); plt.close(fig)


# --------------------------------------------------------------------------- Style B
def style_b(t, st, out):
    """Dark square social card: Fossil / Nuclear / Renewable, hero number."""
    cls = t.T.groupby(CLASS_OF).sum().T.reindex(columns=["Fossil", "Nuclear", "Renewable"]).fillna(0)
    share = cls.div(cls.sum(axis=1), axis=0) * 100
    yrs = share.index.values
    bg, ink, mute = "#0f1419", "#f2f2f2", "#9aa4ad"
    col = {"Fossil": "#6b7178", "Nuclear": "#e0569a", "Renewable": "#3fc380"}
    fig = plt.figure(figsize=(5.4, 5.4), dpi=200, facecolor=bg)
    ax = fig.add_axes([0.09, 0.14, 0.7, 0.5], facecolor=bg)
    present = [c for c in share.columns if share[c].max() > 0]
    ax.stackplot(yrs, [share[c].values for c in present], colors=[col[c] for c in present],
                 edgecolor=bg, linewidth=1.0)
    ax.set_xlim(yrs[0], yrs[-1]); ax.set_ylim(0, 100)
    ax.set_yticks([0, 50, 100]); ax.set_yticklabels(["0%", "50%", "100%"])
    ax.set_xticks([yrs[0], 2000, 2010, 2020, yrs[-1]] if yrs[-1] - 2020 > 2 else [yrs[0], 2000, 2010, 2020])
    for s in ax.spines.values(): s.set_visible(False)
    ax.tick_params(length=0, colors=mute, labelsize=9)
    last = share.iloc[-1]
    cum = np.cumsum([last[c] for c in present]); mids = cum - np.array([last[c] for c in present]) / 2
    pos = spread_labels(list(mids), 9, 4, 96)
    for c, m, p in zip(present, mids, pos):
        if last[c] < 0.5: continue
        ax.annotate(f"{c}\n{fmt_pct(last[c])}", xy=(yrs[-1], m), xytext=(yrs[-1] + 1.2, p),
                    fontsize=9.5, color=ink, va="center", annotation_clip=False, linespacing=1.1,
                    arrowprops=dict(arrowstyle="-", color=mute, lw=0.6, shrinkA=0, shrinkB=0))
    name = STATE_NAMES.get(st, st)
    r0, r1 = share["Renewable"].iloc[0], last["Renewable"]
    fig.text(0.09, 0.9, name.upper(), fontsize=12, color=mute, fontweight="bold")
    fig.text(0.09, 0.765, fmt_pct(r1), fontsize=54, color=col["Renewable"], fontweight="bold")
    fig.text(0.42, 0.80, f"of electricity generated\nfrom renewables in {yrs[-1]}",
             fontsize=12, color=ink, linespacing=1.15)
    fig.text(0.42, 0.765, f"up from {fmt_pct(r0)} in {yrs[0]}", fontsize=10, color=mute)
    legend_row(fig, present, 0.68, col, ink, x=0.09, fs=9.5)
    fig.text(0.09, 0.035, "Source: U.S. EIA (EIA-906/920/923). Share of in-state generation.",
             fontsize=7.5, color=mute)
    fig.savefig(out, facecolor=bg); plt.close(fig)


# --------------------------------------------------------------------------- Style C
def style_c(t, st, out):
    """Absolute generation (TWh) stacked area: shows growth, not just mix."""
    twh = t / 1e6
    yrs = twh.index.values
    present = [g for g in GROUPS if twh[g].max() / twh.sum(axis=1).max() >= 0.005]
    bg = "#faf8f4"
    fig = plt.figure(figsize=(8, 5), dpi=200, facecolor=bg)
    ax = fig.add_axes([0.08, 0.17, 0.67, 0.6], facecolor=bg)
    ax.stackplot(yrs, [twh[g].values for g in present], colors=[COLORS[g] for g in present],
                 edgecolor=bg, linewidth=0.8)
    top = twh[present].sum(axis=1).max()
    ax.set_xlim(yrs[0], yrs[-1]); ax.set_ylim(0, top * 1.05)
    for s in ["top", "right", "left"]: ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color("#bbb")
    ax.tick_params(length=0, colors="#555", labelsize=9, pad=6)
    ax.grid(axis="y", color="#e4e0d8", linewidth=0.6); ax.set_axisbelow(True)
    ax.set_ylabel("Terawatt-hours", color="#555", fontsize=9)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: "" if v == 0 else f"{v:,g}"))
    last = twh.iloc[-1]
    cum = np.cumsum([last[g] for g in present]); mids = cum - np.array([last[g] for g in present]) / 2
    keep = [(g, m) for g, m in zip(present, mids) if last[g] / last.sum() >= 0.005]
    pos = spread_labels([m for _, m in keep], top * 0.065, top * 0.03, top * 1.03)
    for (g, m), p in zip(keep, pos):
        ax.annotate(f"{g}  {last[g]:,.1f}", xy=(yrs[-1], m), xytext=(yrs[-1] + 0.9, p),
                    fontsize=9, color="#222", va="center", annotation_clip=False,
                    arrowprops=dict(arrowstyle="-", color="#999", lw=0.6, shrinkA=0, shrinkB=0))
    name = STATE_NAMES.get(st, st)
    tot0, tot1 = twh.iloc[0].sum(), twh.iloc[-1].sum()
    fig.text(0.08, 0.91, f"How {name} makes its electricity", fontsize=17, fontweight="bold", color="#111")
    fig.text(0.08, 0.845, f"Annual generation by source in terawatt-hours. Total output went from "
             f"{tot0:,.0f} TWh in {yrs[0]} to {tot1:,.0f} TWh in {yrs[-1]}.", fontsize=10.5, color="#444")
    footer(fig, SOURCE_NOTE.replace("Shares of in-state generation", "In-state generation"), "#777", x=0.08)
    qa(fig, out); fig.savefig(out, facecolor=bg); plt.close(fig)


if __name__ == "__main__":
    src, outdir = sys.argv[1], sys.argv[2]
    states = sys.argv[3:] or ["IA"]
    if states == ["ALL"]:
        states = sorted(k for k in STATE_NAMES)
    os.makedirs(outdir, exist_ok=True)
    df = load(src)
    for st in states:
        t = state_table(df, st)
        style_a(t, st, f"{outdir}/{st}_A_share.png")
        style_c(t, st, f"{outdir}/{st}_C_twh.png")
        print("done", st)
    print("\n".join(ISSUES) or "QA: no text collisions")
