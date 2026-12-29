"""Rolling-horizon replay of the storm: plan every hour, execute the next hour against the true airport throughput.

    for each hour t:   policy.plan(state, capacity forecast, t)      # optimiser or legacy
                       execute(state, true capacity, t, t + 1 h)     # aircraft, crews, slots must really be there

Execution is the same for every policy. A flight departs only if its aircraft is at the gate and turned, its
crew is there and legal, and the airport has a departure slot now and an arrival slot at the destination
(a ground-delay programme). Otherwise it slips; a flight that slips past the maximum delay is cancelled.
"""
from __future__ import annotations

import heapq
import json
import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import capacity, data, network
from .hotel import HotelDesk
from .state import CANCELLED, DEPARTED, SCHEDULED, State

ROOT = Path(__file__).resolve().parents[1]


def execute(st: State, cap, t0: int, t1: int) -> dict:
    r = st.r
    F = np.where((st.status == SCHEDULED) & (st.plan_dep < t1))[0]
    heap = [(max(int(st.plan_dep[f]), t0), int(f)) for f in F]
    heapq.heapify(heap)
    flown = slips = 0
    while heap:
        dep, f = heapq.heappop(heap)
        if st.status[f] != SCHEDULED:
            continue
        o, d = int(st.orig[f]), int(st.dest[f])
        a, c = int(st.plan_ac[f]), int(st.plan_crew[f])
        new = dep
        if st.ac_loc[a] != o:
            new = t1                                   # aircraft not here: back to the planner
        elif st.ac_ready[a] > dep:
            new = int(st.ac_ready[a])
        elif c < 0:
            new = t1
        else:
            ok, why = st.crews.check(c, o, dep, dep + int(st.block[f]))
            if not ok and why in ("rest", "callout") and st.crews.check_flat(c, o, dep, dep + int(st.block[f]))[0]:
                st.hotel_desk_fails.add(f)             # legal under the flat 10 h rule, not hotel to hotel
            if not ok:
                new = int(st.crews.ready[c]) if why == "connection" else t1
            elif not st.slot_free(cap, f, dep):
                new = (dep // 60 + 1) * 60
        if new != dep:
            slips += 1
            if new - st.sched_dep[f] > max(r.delay_options):
                st.cancel(f, dep, "slipped past the 6 h maximum delay during execution")
            elif new < t1:
                heapq.heappush(heap, (new, f))
            else:
                st.plan_dep[f] = new
            continue
        arr = dep + int(st.block[f])
        st.take_slot(f, dep)
        st.status[f] = DEPARTED
        st.act_dep[f], st.act_arr[f], st.fly_ac[f], st.fly_crew[f] = dep, arr, a, c
        st.ac_loc[a], st.ac_ready[a] = d, arr + int(st.turn[f])
        st.crews.fly(c, o, d, dep, arr)
        for rc in st.deadheads.get(f, []):
            if st.crews.loc[rc] == o and st.crews.ready[rc] <= dep:
                st.crews.ride(rc, o, d, dep, arr)
        flown += 1
    return {"flown": flown, "slips": slips}


def setup(start="2026-01-22", end="2026-01-30", hotel: bool = False):
    s, m, tz = data.load(ROOT / "data")
    cache = ROOT / "results" / f"net_{start}_{end}.pkl"
    if cache.exists():
        net = pickle.loads(cache.read_bytes())
    else:
        net = network.build(s, tz, start, end)
        cache.parent.mkdir(exist_ok=True)
        cache.write_bytes(pickle.dumps(net))
    st = State(net)
    h0, h1 = int(st.sched_dep.min() // 60) - 2, int(st.sched_dep.max() // 60) + 48
    base = (pd.Timestamp("2026-01-08") - pd.Timestamp("2026-01-01")).days * 24
    cap = capacity.Capacity(m, st.airports, h0, h1, (base, base + 14 * 24))
    if hotel:                                      # crews need rooms; rest counts from hotel to hotel
        st.crews.attach_hotel(HotelDesk.build(net, st, cap))
    return net, st, cap, s


def run(policy, start="2026-01-22", end="2026-01-30", until: int | None = None, verbose=True, finalize=True,
        hotel: bool = False):
    net, st, cap, _ = setup(start, end, hotel)
    r = st.r
    t = (int(st.sched_dep.min()) // 60) * 60
    t_end = until or int(st.sched_dep.max()) + max(r.delay_options) + 60
    wall = time.perf_counter()
    while t < t_end:
        rec = policy.plan(st, cap, t)
        ex = execute(st, cap, t, t + r.epoch)
        st.crews.check_in(t + r.epoch)
        rec.update(ex)
        if verbose and (t // 60) % 6 == 0:
            done = (st.status != SCHEDULED) & (st.sched_dep < t)
            keys = ("uncovered", "held", "shortfall", "desk_queue", "violations")
            print(f"{pd.Timestamp(data.EPOCH) + pd.Timedelta(minutes=t):%m-%d %H:%M}Z "
                  f"done={done.sum():5d} cancelled={(st.status == CANCELLED).sum():5d} "
                  f"plan={rec.get('seconds', 0):5.1f}s {json.dumps({k: rec[k] for k in rec if k in keys})}", flush=True)
        t += r.epoch
    if finalize:                                   # end of the replay window: nothing left to fly
        for f in np.where(st.status == SCHEDULED)[0]:
            st.cancel(f, t, "end of replay window")
    print(f"replay done in {time.perf_counter() - wall:.0f}s")
    return net, st, policy.log
