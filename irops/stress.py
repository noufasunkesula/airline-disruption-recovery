"""Stress test: a full contract hotel plus a late inbound, at the storm hub, on the worst night.

Suggested by a crew-accommodations analyst: "that pairing breaks the shuttle math and the room count at once".

    python -m irops.stress --planner blind       # flat 10 h rule
    python -m irops.stress --planner aware-now   # hotel to hotel, room tier from tonight's occupancy only
    python -m irops.stress --planner aware       # hotel to hotel, counts the crews who will reach the desk first

The night of 25 Jan 2026 at the storm hub (20:00-00:00 local is 02:00-06:00Z on the 26th):
  - full contract hotel: from 18:00Z on the 25th to 18:00Z on the 26th the contract block is already taken
    (crews stranded from the day before), so tonight's arrivals start in the overflow hotel;
  - late inbound: evening arrivals into the hub hold and de-ice for an extra 90 min. The planner does not see
    this coming: it plans with the scheduled block and only learns the real release when the flight lands.
Measured on the next morning's departure bank from the hub (05:00-12:00 local).
Everything else (storm capacity, rooms elsewhere, rules) is the same hotel world as the backtest.
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from . import data
from .hotel import HotelDesk
from .recovery import Optimizer
from .replay import ROOT, execute, setup
from .state import CANCELLED, DEPARTED

STATION = "DFW"
LATE_MIN = 90


def _z(ts: str) -> int:
    return int((pd.Timestamp(ts, tz="UTC") - data.EPOCH).total_seconds() // 60)


HOLD = (_z("2026-01-25 18:00"), _z("2026-01-26 18:00"))      # contract block already full
LATE = (_z("2026-01-26 02:00"), _z("2026-01-26 06:00"))      # scheduled arrivals that come in late
BANK = (_z("2026-01-26 11:00"), _z("2026-01-26 18:00"))      # next morning's departures
END = _z("2026-01-26 20:00")


class FullHotel(HotelDesk):
    """The same desk, with the hub's contract block taken by crews from the night before."""

    def __init__(self, desk: HotelDesk, s: int):
        super().__init__(desk.rooms, desk.transport, desk.ratio_of, desk.r)
        self.s = s

    def rest_needed(self, s, release, occupied):
        if s == self.s and HOLD[0] <= release < HOLD[1]:
            occupied += int(self.rooms[s])
        return super().rest_needed(s, release, occupied)


def run(planner: str) -> dict:
    _net, st, cap, _ = setup(hotel=True)
    s = st.airports.index(STATION)
    b = st.crews
    st.block = st.block.copy()                        # writable: the late inbound edits it
    b.attach_hotel(FullHotel(b.hotel, s))
    b.project_rooms = planner == "aware"
    pol = Optimizer(hotel_aware=planner != "blind")

    late = np.where((st.dest == s) & (st.sched_dep + st.block >= LATE[0]) & (st.sched_dep + st.block < LATE[1]))[0]
    bank = np.where((st.orig == s) & (st.sched_dep >= BANK[0]) & (st.sched_dep < BANK[1]))[0]
    landed_late, nights = set(), []
    t = (int(st.sched_dep.min()) // 60) * 60
    while t < END:
        pol.plan(st, cap, t)
        pending = late[st.status[late] == 0]
        st.block[pending] += LATE_MIN                 # the surprise: only execution sees it
        execute(st, cap, t, t + 60)
        flew = pending[st.status[pending] == DEPARTED]
        landed_late.update(int(st.fly_crew[f]) for f in flew)
        st.block[pending[st.status[pending] != DEPARTED]] -= LATE_MIN
        before = b.in_hotel.copy()
        b.check_in(t + 60)
        for c in np.where(b.in_hotel & ~before & (b.loc == s))[0]:
            if HOLD[0] <= b.release[c] < HOLD[1]:
                nights.append({"crew": int(c), "late": int(c) in landed_late, "tier": int(b.hotel_tier[c]),
                               "rest": int(b.rest_need[c]), "release": int(b.release[c])})
        t += 60

    n = pd.DataFrame(nights)
    flown = bank[st.status[bank] == DEPARTED]
    delay = st.act_dep[flown] - st.sched_dep[flown]
    fails = sorted(st.hotel_desk_fails)
    bank_fails = [f for f in fails if f in set(bank.tolist())]
    out = {
        "planner": planner,
        "late_inbound_flights": len(late),
        "crews_resting_at_hub": len(n),
        "late_crews_resting_at_hub": int(n.late.sum()) if len(n) else 0,
        "late_crew_tiers": n[n.late].tier.value_counts().sort_index().to_dict() if len(n) else {},
        "late_crew_rest_h_median": round(float(n[n.late].rest.median()) / 60, 2) if len(n) and n.late.any() else None,
        "late_crew_rest_h_min": round(float(n[n.late].rest.min()) / 60, 2) if len(n) and n.late.any() else None,
        "late_crew_rest_h_max": round(float(n[n.late].rest.max()) / 60, 2) if len(n) and n.late.any() else None,
        "morning_bank_flights": len(bank),
        "morning_bank_on_time_15": round(float((delay <= 15).sum() / len(bank)), 4),
        "morning_bank_cancelled": int((st.status[bank] == CANCELLED).sum()),
        "morning_bank_still_waiting": int((st.status[bank] == 0).sum()),
        "morning_bank_avg_delay_min": round(float(delay.mean()), 1) if len(delay) else None,
        "hotel_desk_fails_total": len(fails),
        "hotel_desk_fails_morning_bank": len(bank_fails),
        "hotel_desk_fails_flown_late": int((st.status[fails] == DEPARTED).sum()) if fails else 0,
    }
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--planner", choices=["blind", "aware-now", "aware"], required=True)
    p.add_argument("--runs", type=int, default=3,
                   help="repeat the replay: the solvers stop at a time limit, so results vary a little per run")
    a = p.parse_args()
    path = ROOT / "results" / f"stress_hotel_{a.planner}.json"
    runs = []
    for i in range(a.runs):
        runs.append(run(a.planner))
        keys = [k for k, v in runs[0].items() if isinstance(v, (int, float))]
        vals = {k: [r[k] for r in runs if r.get(k) is not None] for k in keys}
        out = {"planner": a.planner, "runs": len(runs),
               "range": {k: [min(v), max(v)] for k, v in vals.items() if v},
               "each_run": runs}
        path.write_text(json.dumps(out, indent=1))      # saved after every run, so nothing is lost
        print(f"run {i + 1}/{a.runs}", json.dumps(runs[-1]), flush=True)


if __name__ == "__main__":
    main()
