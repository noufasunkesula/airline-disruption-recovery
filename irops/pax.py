"""Passenger re-accommodation and passenger-level scoring.

A passenger group is disrupted if a leg is cancelled or the connection is missed (< 40 min). Disrupted groups are
re-accommodated hour by hour, in the order they were disrupted, by a MILP over candidate paths (direct or one
stop via a hub, up to 48 h) with the real spare seats left on operated flights:

    min  sum_g,p  x[g,p] * (arrival_p - scheduled_arrival_g)  +  stranded_g * (48 h + refund)
    s.t. sum_p x[g,p] + stranded_g = count_g          for every group
         sum_(g,p uses f) x[g,p] <= spare_seats[f]    for every flight

The same re-accommodation runs for every policy, so differences come from the flight plan itself.
"""
from __future__ import annotations

import bisect
from collections import defaultdict

import numpy as np
import pandas as pd
from scipy.optimize import LinearConstraint, milp
from scipy.sparse import coo_matrix

from .config import DEFAULT
from .state import CANCELLED, DEPARTED

STRANDED_MIN = 48 * 60


def reaccommodate(out: pd.DataFrame, pax: pd.DataFrame, hubs: list[str], cfg=DEFAULT) -> pd.DataFrame:
    r = cfg.rules
    flown = out.status.to_numpy() == DEPARTED
    canc = out.status.to_numpy() == CANCELLED
    adep, aarr, ctime = out.act_dep.to_numpy(), out.act_arr.to_numpy(), out.cancel_time.to_numpy()
    sdep = out.sched_dep.to_numpy()
    orig, dest = out.orig.to_numpy(), out.dest.to_numpy()
    seats = out.seats.to_numpy().astype(int)
    onboard = np.zeros(len(out), int)

    l1, l2, cnt = pax.leg1.to_numpy(), pax.leg2.to_numpy(), pax["count"].to_numpy()
    n = len(pax)
    final_arr = np.full(n, -1)
    disrupted = np.zeros(n, bool)
    where = np.empty(n, object)
    ready = np.zeros(n, int)
    for g in range(n):
        a, b = l1[g], l2[g]
        if canc[a]:
            disrupted[g], where[g] = True, orig[a]
            ready[g] = max(ctime[a] + 60, sdep[a] - 120)
            continue
        onboard[a] += cnt[g]
        if b < 0:
            final_arr[g] = aarr[a]
        elif canc[b]:
            disrupted[g], where[g] = True, dest[a]
            ready[g] = max(aarr[a] + r.min_pax_connect, ctime[b])
        elif aarr[a] + r.min_pax_connect > adep[b]:
            disrupted[g], where[g] = True, dest[a]
            ready[g] = aarr[a] + r.min_pax_connect
        else:
            onboard[b] += cnt[g]
            final_arr[g] = aarr[b]
    spare = np.maximum(seats - onboard, 0)

    # Operated flights indexed by (orig, dest) and by orig, sorted by departure.
    od = defaultdict(list)
    for f in np.where(flown)[0]:
        od[(orig[f], dest[f])].append((adep[f], f))
    for k in od:
        od[k].sort()
    od_deps = {k: [d for d, _ in v] for k, v in od.items()}

    def paths(loc, to, t):
        out_p = []
        k = (loc, to)
        if k in od:
            i = bisect.bisect_left(od_deps[k], t)
            out_p += [((f,), aarr[f]) for _, f in od[k][i:i + 4] if adep[f] <= t + r.rebook_window]
        for h in hubs:
            if h in (loc, to) or (loc, h) not in od or (h, to) not in od:
                continue
            i = bisect.bisect_left(od_deps[(loc, h)], t)
            for _, f1 in od[(loc, h)][i:i + 2]:
                j = bisect.bisect_left(od_deps[(h, to)], aarr[f1] + r.min_pax_connect)
                for _, f2 in od[(h, to)][j:j + 2]:
                    if adep[f2] <= t + r.rebook_window:
                        out_p.append(((f1, f2), aarr[f2]))
        out_p.sort(key=lambda p: p[1])
        return out_p[:8]

    dest_g = pax.dest.to_numpy()
    sched_arr = pax.sched_arr.to_numpy()
    new_arr = final_arr.copy()
    stranded = np.zeros(n, int)
    rebooked = np.zeros(n, int)
    dis = np.where(disrupted)[0]
    for hour in np.unique(ready[dis] // 60):
        batch = dis[ready[dis] // 60 == hour]
        cols, cost, ub = [], [], []
        for g in batch:
            for legs, arr in paths(where[g], dest_g[g], ready[g]):
                cols.append((g, legs, arr))
                cost.append(float(arr - sched_arr[g]))
                ub.append(cnt[g])
        if not cols:
            stranded[batch] = cnt[batch]
            continue
        gi = {g: i for i, g in enumerate(batch)}
        nvar = len(cols) + len(batch)                         # path vars + stranded vars
        cost += [float(STRANDED_MIN + cfg.costs.stranded_pax)] * len(batch)
        ub += [int(cnt[g]) for g in batch]
        R, C, V, lo, hi = [], [], [], [], []
        for j, (g, _legs, _) in enumerate(cols):
            R.append(gi[g])
            C.append(j)
            V.append(1)
        for i, g in enumerate(batch):
            R.append(i)
            C.append(len(cols) + i)
            V.append(1)
            lo.append(cnt[g])
            hi.append(cnt[g])
        used_f = sorted({f for _, legs, _ in cols for f in legs})
        fi = {f: len(batch) + k for k, f in enumerate(used_f)}
        for j, (_, path, _) in enumerate(cols):
            for f in path:
                R.append(fi[f])
                C.append(j)
                V.append(1)
        lo += [0] * len(used_f)
        hi += [int(spare[f]) for f in used_f]
        A = coo_matrix((V, (R, C)), shape=(len(batch) + len(used_f), nvar)).tocsr()
        res = milp(np.array(cost), integrality=np.ones(nvar), bounds=(0, np.array(ub, float)),
                   constraints=LinearConstraint(A, lo, hi), options={"time_limit": 20, "disp": False})
        x = np.round(res.x).astype(int) if res.x is not None else np.r_[np.zeros(len(cols), int), cnt[batch]]
        worst = {}
        for j, (g, legs, arr) in enumerate(cols):
            if x[j] > 0:
                rebooked[g] += x[j]
                worst[g] = max(worst.get(g, -1), arr)
                for f in legs:
                    spare[f] -= x[j]
        for i, g in enumerate(batch):
            stranded[g] = x[len(cols) + i]
            new_arr[g] = worst.get(g, -1)
    delay = np.where(new_arr >= 0, np.maximum(new_arr - sched_arr, 0), STRANDED_MIN)
    return pd.DataFrame({"gid": pax.gid, "count": cnt, "disrupted": disrupted, "rebooked": rebooked,
                         "stranded": stranded, "final_arr": new_arr, "delay_min": delay,
                         "date": out.date.to_numpy()[l1]})
