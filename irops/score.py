"""KPIs for each policy, the way an airline operations centre reports a disruption.

    python -m irops.score            # scores every results/outcome_*.parquet and writes results/summary.json
"""
from __future__ import annotations

import json
import pickle

import numpy as np
import pandas as pd

from . import pax as paxmod
from .config import DEFAULT
from .replay import ROOT
from .state import CANCELLED, DEPARTED

STORM = ("2026-01-24", "2026-01-28")


def score(out: pd.DataFrame, net, log: pd.DataFrame | None = None, cfg=DEFAULT) -> dict:
    c = cfg.costs
    flown = out.status == DEPARTED
    canc = out.status == CANCELLED
    arr_delay = (out.act_arr - (out.sched_dep + out.block)).where(flown)
    p = paxmod.reaccommodate(out, net.pax, net.hubs, cfg)
    cnt = p["count"]
    pax_delay = (cnt - p.stranded) * p.delay_min + p.stranded * paxmod.STRANDED_MIN
    storm = out.date.between(*STORM)
    pstorm = p.date.between(*STORM)
    swaps = int((flown & (out.aircraft != out.planned_aircraft)).sum())
    cost = (canc.sum() * c.cancel_fixed + (out.pax * canc).sum() * c.cancel_per_pax
            + (arr_delay.clip(lower=0).fillna(0) * c.flight_delay_per_min).sum()
            + (pax_delay.sum() * c.pax_delay_per_min) + p.stranded.sum() * c.stranded_pax)
    by_day = pd.DataFrame({
        "scheduled": out.groupby("date").size(),
        "cancelled": canc.groupby(out.date).sum(),
        "otp15": (arr_delay <= 15).groupby(out.date).sum() / flown.groupby(out.date).sum(),
        "pax_disrupted": (cnt * p.disrupted).groupby(p.date).sum(),
        "pax_stranded": p.stranded.groupby(p.date).sum(),
        "pax_delay_h": (pax_delay / 60).groupby(p.date).sum(),
    })
    by_day["cancel_rate"] = by_day.cancelled / by_day.scheduled
    res = {
        "flights": int(len(out)), "cancelled": int(canc.sum()), "cancel_rate": float(canc.mean()),
        "storm_cancel_rate": float(canc[storm].mean()),
        "otp15": float((arr_delay <= 15).sum() / flown.sum()),
        "avg_arr_delay_min": float(arr_delay.clip(lower=0).mean()),
        "pax": int(cnt.sum()), "pax_disrupted": int(cnt[p.disrupted].sum()),
        "pax_rebooked": int(p.rebooked.sum()), "pax_stranded": int(p.stranded.sum()),
        "pax_delay_hours": float(pax_delay.sum() / 60), "storm_pax_delay_hours": float(pax_delay[pstorm].sum() / 60),
        "avg_pax_delay_min": float(pax_delay.sum() / cnt.sum()),
        "aircraft_swaps": swaps, "disruption_cost_usd": float(cost),
        "by_day": {d: {k: (float(v) if pd.notna(v) else None) for k, v in row.items()} for d, row in by_day.iterrows()},
    }
    if log is not None and "seconds" in log and log.seconds.max() > 0:
        s = log.seconds
        res |= {"plan_seconds_p50": float(s.median()), "plan_seconds_p95": float(s.quantile(0.95)),
                "plan_seconds_max": float(s.max()), "epochs": int(len(s))}
        for k in ("violations", "uncovered", "held", "reserves", "deadheads", "repaired"):
            if k in log:
                res[f"sum_{k}"] = int(log[k].sum())
    return res


def actual(net) -> dict:
    s = pd.read_parquet(ROOT / "data" / "schedule.parquet")
    s = s[s.date.isin(set(net.flights.date))]
    storm = s.date.between(*STORM)
    d = s.groupby("date").cancelled.mean()
    return {"flights": int(len(s)), "cancelled": int(s.cancelled.sum()), "cancel_rate": float(s.cancelled.mean()),
            "storm_cancel_rate": float(s.cancelled[storm].mean()),
            "otp15": float((s.arr_delay[s.cancelled == 0] <= 15).mean()),
            "by_day": {k: {"cancel_rate": float(v)} for k, v in d.items()}}


def main():
    net = pickle.loads((ROOT / "results" / "net_2026-01-22_2026-01-30.pkl").read_bytes())
    summary = {"actual_carrier_a": actual(net)}
    for f in sorted((ROOT / "results").glob("outcome_*.parquet")):
        name = f.stem.removeprefix("outcome_")
        lp = ROOT / "results" / f"log_{name}.csv"
        log = pd.read_csv(lp) if lp.exists() else None
        summary[name] = score(pd.read_parquet(f), net, log)
        cj = ROOT / "results" / f"crew_{name}.json"
        if cj.exists():
            summary[name] |= json.loads(cj.read_text())
    (ROOT / "results" / "summary.json").write_text(json.dumps(summary, indent=1, default=float))
    keys = ["cancel_rate", "storm_cancel_rate", "otp15", "pax_disrupted", "pax_stranded", "pax_delay_hours",
            "reserve_calls", "deadheads", "disruption_cost_usd", "plan_seconds_p50", "plan_seconds_p95",
            "sum_violations"]
    tab = pd.DataFrame({k: {kk: v.get(kk, np.nan) for kk in keys} for k, v in summary.items()})
    with pd.option_context("display.width", 200, "display.float_format", "{:,.3f}".format):
        print(tab)


if __name__ == "__main__":
    main()
