"""Aircraft recovery: a time-space network MILP over every fleet, solved with HiGHS.

For each remaining flight f in the horizon we create one arc per allowed delay d (a "flight copy").
Aircraft of one fleet are a flow: they wait on ground arcs at an airport and move on flight copies.

    min   sum_f,d  delay_cost(f,d) x[f,d]  +  sum_f cancel_cost(f) (1 - sum_d x[f,d])  +  pos_cost * short[k,a]
    s.t.  flow conservation at every (fleet, airport, time) node, supplies = where aircraft are now
          sum_d x[f,d] <= 1                                    (fly once, or cancel)
          deps + arrs at (airport, hour) <= forecast slots       (airport throughput under the storm)
          sink[k,a] + short[k,a] >= target[k,a]                (aircraft positioned for the next wave)
          x[f,d] = 0 when dep < earliest legal crew time       (feedback cuts from crew recovery)

The flow is then decomposed into tails, keeping each flight on its originally planned aircraft when possible.
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from scipy.optimize import LinearConstraint, milp
from scipy.sparse import coo_matrix

from .state import SCHEDULED, State


@dataclass
class AircraftPlan:
    flights: np.ndarray        # flights considered
    dep: dict                  # f -> planned departure (flown)
    ac: dict                   # f -> aircraft
    cancelled: list            # f cancelled by the plan
    shortfall: int
    objective: float
    seconds: float
    status: str
    n_vars: int


def _targets(st: State, t_end: int) -> dict[tuple[int, int], int]:
    """Where each aircraft is needed at horizon end: the origin of its next scheduled flight."""
    if not hasattr(st, "_ac_seq"):
        order = np.lexsort((st.sched_dep, st.orig_ac))
        st._ac_seq = {}
        for a in np.unique(st.orig_ac):
            idx = order[st.orig_ac[order] == a]
            st._ac_seq[a] = (st.sched_dep[idx], st.orig[idx], st.dest[idx])
    tgt: dict[tuple[int, int], int] = defaultdict(int)
    for a in range(len(st.ac_names)):
        if a not in st._ac_seq:
            continue
        deps, origs, dests = st._ac_seq[a]
        k = np.searchsorted(deps, t_end)
        where = origs[k] if k < len(deps) else dests[-1]
        tgt[(st.fleet_of_ac[a], where)] += 1
    return tgt


def solve(st: State, cap, now: int, cuts: dict[int, int | None] | None = None,
          time_limit: float = 30.0) -> AircraftPlan:
    r, c = st.r, st.cfg.costs
    cuts = cuts or {}
    t_end = now + r.horizon
    F = np.where((st.status == SCHEDULED) & (st.plan_dep < t_end))[0]
    t0 = time.perf_counter()

    cols_cost, cols_lb, cols_ub, cols_int = [], [], [], []
    copy_of: list[tuple[int, int]] = []           # column -> (flight, dep)
    rows = defaultdict(list)                      # node/cap/once row key -> [(col, coef)]
    node_supply: dict = defaultdict(int)
    node_times: dict = defaultdict(set)

    def col(cost, ub=1.0, integer=1):
        cols_cost.append(cost)
        cols_lb.append(0.0)
        cols_ub.append(ub)
        cols_int.append(integer)
        return len(cols_cost) - 1

    # Aircraft supplies.
    for a in range(len(st.ac_names)):
        k, loc, t = st.fleet_of_ac[a], st.ac_loc[a], max(int(st.ac_ready[a]), now)
        node_supply[(k, loc, t)] += 1
        node_times[(k, loc)].add(t)

    cancel_cost_total = 0.0
    for f in F:
        k = st.fleet[f]
        cancel_cost = c.cancel_fixed + st.pax[f] * c.cancel_per_pax
        cancel_cost_total += cancel_cost
        earliest = max(now, cuts.get(f) or now)
        if cuts.get(f, 0) is None:
            continue                               # crew recovery proved no legal crew: cancel
        per_min = st.pax[f] * c.pax_delay_per_min + c.flight_delay_per_min
        for d in r.delay_options:
            dep = int(st.sched_dep[f]) + d
            if dep < earliest:
                continue
            arr = dep + int(st.block[f])
            j = col(d * per_min - cancel_cost)
            copy_of.append((f, dep))
            o, de = st.orig[f], st.dest[f]
            node_times[(k, o)].add(dep)
            node_times[(k, de)].add(arr + int(st.turn[f]))
            rows[("out", k, o, dep)].append(j)
            rows[("in", k, de, arr + int(st.turn[f]))].append(j)
            rows[("once", f)].append(j)
            rows[("cap", o, dep // 60)].append(j)
            rows[("cap", de, arr // 60)].append(j)
    n_copy = len(cols_cost)

    # Ground arcs between consecutive events at each (fleet, airport), last one into the sink.
    A_rows, A_cols, A_vals, lo, hi = [], [], [], [], []
    ri = 0

    def add_row(entries, lb, ub):
        nonlocal ri
        for j, v in entries:
            A_rows.append(ri)
            A_cols.append(j)
            A_vals.append(v)
        lo.append(lb)
        hi.append(ub)
        ri += 1

    tgt = _targets(st, t_end)
    short_cols = []
    for (k, a), times in node_times.items():
        ts = sorted(times)
        g = [col(0.0, ub=np.inf, integer=0) for _ in ts]          # g[i]: ground arc leaving node i
        for i, t in enumerate(ts):
            ent = [(g[i], -1.0)] + [(j, -1.0) for j in rows.get(("out", k, a, t), [])]
            ent += [(j, 1.0) for j in rows.get(("in", k, a, t), [])]
            if i > 0:
                ent.append((g[i - 1], 1.0))
            s = node_supply.get((k, a, t), 0)
            add_row(ent, -s, -s)
        need = tgt.get((k, a), 0)
        if need:
            short = col(c.out_of_position, ub=need, integer=0)
            short_cols.append(short)
            add_row([(g[-1], 1.0), (short, 1.0)], need, np.inf)
    for key, js in rows.items():
        if key[0] == "once":
            add_row([(j, 1.0) for j in js], 0, 1)
        elif key[0] == "cap":
            _, a, h = key
            free = max(cap.forecast(a, h, now, r.forecast_exact) - st.used[(a, h)], 0)
            if free < len(js):
                add_row([(j, 1.0) for j in js], 0, free)

    n = len(cols_cost)
    A = coo_matrix((A_vals, (A_rows, A_cols)), shape=(ri, n)).tocsr()
    res = milp(np.array(cols_cost), integrality=np.array(cols_int),
               bounds=(np.array(cols_lb), np.array(cols_ub)),
               constraints=LinearConstraint(A, np.array(lo), np.array(hi)),
               options={"time_limit": time_limit, "mip_rel_gap": 0.02, "disp": False})
    secs = time.perf_counter() - t0
    if res.x is None:
        return AircraftPlan(F, {}, {}, [], 0, np.nan, secs, f"failed:{res.message}", n)

    x = res.x
    chosen = sorted((copy_of[j] for j in range(n_copy) if x[j] > 0.5), key=lambda p: p[1])
    flown = {f for f, _ in chosen}
    shortfall = int(round(x[short_cols].sum())) if short_cols else 0
    dep_of, ac_of, unassigned = _decompose(st, chosen, now)
    cancelled = [int(f) for f in F if f not in flown or f in unassigned]
    for f in unassigned:
        dep_of.pop(f, None)
    return AircraftPlan(F, dep_of, ac_of, cancelled, max(shortfall, 0), float(res.fun + cancel_cost_total),
                        secs, "optimal" if res.status == 0 else "time_limit", n)


def _decompose(st: State, chosen: list[tuple[int, int]], now: int):
    """Assign tails along the chosen copies; prefer the planned tail, else the earliest-ready aircraft."""
    pool: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)   # (fleet, airport) -> {ac: ready}
    for a in range(len(st.ac_names)):
        pool[(st.fleet_of_ac[a], st.ac_loc[a])][a] = max(int(st.ac_ready[a]), now)
    dep_of, ac_of, unassigned = {}, {}, set()
    for f, dep in chosen:
        k, o = st.fleet[f], st.orig[f]
        avail = {a: t for a, t in pool[(k, o)].items() if t <= dep}
        if not avail:
            unassigned.add(f)
            continue
        want = st.plan_ac[f]
        a = want if want in avail else min(avail, key=avail.get)
        del pool[(k, o)][a]
        arr = dep + int(st.block[f])
        pool[(k, st.dest[f])][a] = arr + int(st.turn[f])
        dep_of[f], ac_of[f] = dep, a
    return dep_of, ac_of, unassigned
