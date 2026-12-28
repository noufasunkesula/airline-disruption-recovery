"""Run a policy over the whole storm and save the outcome for scoring.

    python -m irops.backtest --policy optimizer
    python -m irops.backtest --policy legacy [--desk 25]
"""
from __future__ import annotations

import argparse
import json

import pandas as pd

from .legacy import Legacy
from .recovery import Optimizer
from .replay import ROOT, run


def outcome(st) -> pd.DataFrame:
    return pd.DataFrame({
        "flight_id": range(st.n), "date": st.date, "orig": [st.airports[i] for i in st.orig],
        "dest": [st.airports[i] for i in st.dest], "sched_dep": st.sched_dep, "block": st.block,
        "status": st.status, "act_dep": st.act_dep, "act_arr": st.act_arr, "cancel_time": st.cancel_time,
        "aircraft": st.fly_ac, "planned_aircraft": st.orig_ac, "crew": st.fly_crew,
        "planned_crew": st.orig_crew, "seats": st.seats, "pax": st.pax,
    })


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--policy", choices=["optimizer", "legacy"], required=True)
    p.add_argument("--desk", type=int, default=None, help="legacy crew-desk re-assignments per hour")
    p.add_argument("--tag", default="")
    a = p.parse_args()
    pol = Optimizer() if a.policy == "optimizer" else Legacy(desk_per_hour=a.desk)
    net, st, log = run(pol)
    name = a.policy + (f"_desk{a.desk}" if a.desk is not None else "") + a.tag
    out = ROOT / "results"
    outcome(st).to_parquet(out / f"outcome_{name}.parquet", index=False)
    pd.DataFrame(log).to_csv(out / f"log_{name}.csv", index=False)
    (out / f"crew_{name}.json").write_text(json.dumps({
        "reserve_calls": int(st.crews.reserve_calls), "deadheads": int(st.crews.deadheads)}))
    print("saved", name)


if __name__ == "__main__":
    main()
