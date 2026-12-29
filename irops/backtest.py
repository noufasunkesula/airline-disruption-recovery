"""Run a policy over the whole storm and save the outcome for scoring.

    python -m irops.backtest --policy optimizer
    python -m irops.backtest --policy legacy [--desk 25]
    python -m irops.backtest --policy optimizer --hotel [--blind]   # crews need rooms; --blind plans as if not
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
    p.add_argument("--hotel", action="store_true", help="world with hotel rooms, transport and 8 h sleep rule")
    p.add_argument("--blind", action="store_true", help="optimizer plans with the flat 10 h rule anyway")
    a = p.parse_args()
    pol = Optimizer(hotel_aware=not a.blind if a.hotel else None) if a.policy == "optimizer" \
        else Legacy(desk_per_hour=a.desk)
    net, st, log = run(pol, hotel=a.hotel)
    name = (a.policy + (f"_desk{a.desk}" if a.desk is not None else "") + ("_hotel" if a.hotel else "")
            + ("_blind" if a.blind else "") + a.tag)
    out = ROOT / "results"
    outcome(st).to_parquet(out / f"outcome_{name}.parquet", index=False)
    pd.DataFrame(log).to_csv(out / f"log_{name}.csv", index=False)
    crew_stats = {"reserve_calls": int(st.crews.reserve_calls), "deadheads": int(st.crews.deadheads)}
    h = st.crews.hotel
    if h is not None:
        crew_stats |= {
            "hotel_desk_fails": len(st.hotel_desk_fails),
            "hotel_desk_fails_flown_late": int((st.status[list(st.hotel_desk_fails)] == 1).sum())
            if st.hotel_desk_fails else 0,
            "check_ins_contract": int(h.check_ins[0]), "check_ins_overflow": int(h.check_ins[1]),
            "check_ins_walked": int(h.check_ins[2]), "contract_rooms": int(h.rooms.sum()),
            "stations_over_contract": int((h.peak_load > 1).sum()),
            "worst_station_load": float(h.peak_load.max()),
        }
    (out / f"crew_{name}.json").write_text(json.dumps(crew_stats))
    print("saved", name)


if __name__ == "__main__":
    main()
