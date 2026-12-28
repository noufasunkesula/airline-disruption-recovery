"""Result charts for the README (dark, 2x).   python -m scripts.plot_results"""
import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from irops.replay import ROOT  # noqa: E402

BG, INK, SUB, GRID = "#1A1C21", "#ECEEF1", "#B3B9C2", "#2E333B"
OPT, REACT, OTHER, REAL = "#338ced", "#e76624", "#00a888", "#8A919C"   # validated dark slots + neutral reference
OUT = ROOT / "media"
plt.rcParams.update({"figure.facecolor": BG, "axes.facecolor": BG, "savefig.facecolor": BG, "text.color": INK,
                     "axes.labelcolor": SUB, "xtick.color": SUB, "ytick.color": SUB, "axes.edgecolor": GRID,
                     "font.family": "DejaVu Sans", "font.size": 11})


def _axes(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)


def throughput():
    m = pd.read_parquet(ROOT / "data" / "movements.parquet")
    m["day"] = pd.Timestamp("2026-01-01") + pd.to_timedelta(m.hour // 24, unit="D")
    d = m.groupby(["airport", "day"])[["sched_other", "actual_other", "sched_a", "actual_a"]].sum().reset_index()
    d = d[d.day.between("2026-01-22", "2026-01-30")]
    fig, axs = plt.subplots(1, 3, figsize=(13, 4.2), sharey=True)
    for ax, ap in zip(axs, ["DFW", "CLT", "PHX"], strict=True):
        x = d[d.airport == ap]
        ax.plot(x.day, x.actual_other / x.sched_other * 100, color=OTHER, lw=2, marker="o", ms=5)
        ax.plot(x.day, x.actual_a / x.sched_a * 100, color=REACT, lw=2, marker="o", ms=5)
        last = x.iloc[5]
        ax.annotate("other airlines", (last.day, last.actual_other / last.sched_other * 100), xytext=(6, 8),
                    textcoords="offset points", color=INK, fontsize=10)
        ax.annotate("Carrier A", (last.day, last.actual_a / last.sched_a * 100), xytext=(6, -14),
                    textcoords="offset points", color=INK, fontsize=10)
        ax.set_title(ap, color=INK, fontsize=13, loc="left", fontweight="bold")
        ax.set_ylim(0, 105)
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%d"))
        _axes(ax)
    axs[0].set_ylabel("% of scheduled movements operated")
    fig.suptitle("Same airports, same storm: the other airlines came back much faster than Carrier A (Jan 2026)",
                 color=INK, fontsize=13.5, x=0.01, ha="left", fontweight="bold")
    fig.text(0.01, 0.005, "Source: US DOT BTS on-time reporting, daily operated / scheduled arrivals + departures.",
             color=SUB, fontsize=9.5)
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    fig.savefig(OUT / "results-storm-throughput.png", dpi=200)


def daily(summary):
    days = list(summary["optimizer"]["by_day"])
    real = [summary["actual_carrier_a"]["by_day"][k]["cancel_rate"] * 100 for k in days]
    lg = [summary["legacy"]["by_day"][k]["cancel_rate"] * 100 for k in days]
    op = [summary["optimizer"]["by_day"][k]["cancel_rate"] * 100 for k in days]
    fig, ax = plt.subplots(figsize=(13, 4.6))
    w = 0.27
    xs = range(len(days))
    for off, vals, col, name in ((-w, real, REAL, "real day (reference)"), (0, lg, REACT, "reactive recovery (twin)"),
                                 (w, op, OPT, "integrated optimiser (twin)")):
        ax.bar([x + off for x in xs], vals, w - 0.03, color=col, label=name)
    for x, v in zip(xs, op, strict=True):
        if v >= 5:
            ax.text(x + w, v + 1.2, f"{v:.0f}%", ha="center", color=INK, fontsize=9.5)
    ax.set_xticks(list(xs), [pd.Timestamp(k).strftime("%a %d") for k in days])
    ax.set_ylabel("flights cancelled (%)")
    ax.legend(frameon=False, labelcolor=INK, loc="upper right")
    _axes(ax)
    ax.set_title("Cancellations by day through the storm", color=INK, fontsize=13.5, loc="left", fontweight="bold")
    fig.text(0.01, 0.01, "Twin = same schedule, crews, aircraft and measured airport throughput for both policies. The "
             "real day had failures the twin does not model.", color=SUB, fontsize=9.5)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(OUT / "results-daily-cancellations.png", dpi=200)


def passengers(summary):
    days = list(summary["optimizer"]["by_day"])
    lg = [summary["legacy"]["by_day"][k]["pax_disrupted"] / 1e3 for k in days]
    op = [summary["optimizer"]["by_day"][k]["pax_disrupted"] / 1e3 for k in days]
    fig, ax = plt.subplots(figsize=(13, 4.2))
    w = 0.38
    xs = range(len(days))
    ax.bar([x - w / 2 for x in xs], lg, w - 0.03, color=REACT, label="reactive recovery")
    ax.bar([x + w / 2 for x in xs], op, w - 0.03, color=OPT, label="integrated optimiser")
    ax.set_xticks(list(xs), [pd.Timestamp(k).strftime("%a %d") for k in days])
    ax.set_ylabel("passengers disrupted (thousands)")
    ax.legend(frameon=False, labelcolor=INK)
    _axes(ax)
    tl, to = summary["legacy"]["pax_disrupted"], summary["optimizer"]["pax_disrupted"]
    ax.set_title(f"Passengers disrupted: {tl / 1e3:,.0f}k → {to / 1e3:,.0f}k ({(to / tl - 1) * 100:.0f}%)", color=INK,
                 fontsize=13.5, loc="left", fontweight="bold")
    fig.tight_layout()
    fig.savefig(OUT / "results-passengers.png", dpi=200)


def solver():
    log = pd.read_csv(ROOT / "results" / "log_optimizer.csv")
    fig, ax = plt.subplots(figsize=(13, 3.6))
    t = pd.to_datetime("2026-01-01") + pd.to_timedelta(log.now, unit="min")
    ax.bar(t, log.seconds, width=0.035, color=OPT)
    ax.axhline(log.seconds.median(), color=SUB, lw=1, ls="--")
    ax.text(t.iloc[-1], log.seconds.median() + 0.8, f"median {log.seconds.median():.1f} s", color=INK, ha="right",
            fontsize=10)
    ax.set_ylabel("seconds per hourly re-plan")
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%a %d"))
    _axes(ax)
    ax.set_title("Re-plan time, every hour of the storm (aircraft MILP + crew CP-SAT + guard, laptop CPU)", color=INK,
                 fontsize=13.5, loc="left", fontweight="bold")
    fig.tight_layout()
    fig.savefig(OUT / "results-solver-time.png", dpi=200)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    s = json.loads((ROOT / "results" / "summary.json").read_text())
    throughput()
    daily(s)
    passengers(s)
    solver()
    print("charts in", OUT)
