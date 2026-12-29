"""Crew recovery with CP-SAT, run on the aircraft plan.

1. Keep: every crew tries to fly its own planned flights at their new times. The first leg that is out of
   position, too tight a connection, or past its duty limit breaks the crew's chain; its remaining flights
   become uncovered and the crew is free from where it stands.
2. Pieces: uncovered flights are chained along their aircraft and cut into duty-legal pieces.
3. Repair (CP-SAT): assign pieces to free line crews at the station, to crews deadheading in on an operated
   flight, or to reserves called out (2 h notice). A crew can take two pieces if the pair is legal in sequence.
4. Feedback: a piece nobody can legally fly returns a cut to aircraft recovery: "not before time T" (the
   earliest a crew can be there and legal), or "cancel" if that is past the maximum delay.
"""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field

from ortools.sat.python import cp_model

from .state import State


@dataclass
class CrewPlan:
    crew_of: dict                   # f -> crew
    deadheads: dict                 # f -> [crews riding]
    uncovered: list                 # flights with no legal crew
    cuts: dict                      # f -> earliest dep (int) or None (cancel)
    kept: int = 0
    repaired: int = 0
    reserves: int = 0
    deadheaded: int = 0
    seconds: float = 0.0
    pieces: int = 0
    status: str = ""
    notes: list = field(default_factory=list)


def solve(st: State, dep_of: dict, ac_of: dict, now: int, time_limit: float = 10.0,
          aware: bool | None = None) -> CrewPlan:
    """aware: plan with hotel-to-hotel rest (True), the flat 10 h rule (False), or the live book's setting."""
    t0 = time.perf_counter()
    r, costs = st.r, st.cfg.costs
    book = st.crews.copy(aware)
    order = sorted(dep_of, key=dep_of.get)
    leg = {f: (int(st.orig[f]), int(st.dest[f]), dep_of[f], dep_of[f] + int(st.block[f])) for f in order}

    # 1. keep
    crew_of, uncovered, broken = {}, [], set()
    for f in order:
        c = int(st.plan_crew[f])
        o, d, dep, arr = leg[f]
        if c >= 0 and c not in broken and book.check(c, o, dep, arr, now)[0]:
            book.fly(c, o, d, dep, arr)
            crew_of[f] = c
        else:
            if c >= 0:
                broken.add(c)
            uncovered.append(f)
    kept = len(crew_of)

    # 2. pieces along each aircraft
    by_ac = defaultdict(list)
    for f in uncovered:
        by_ac[ac_of[f]].append(f)
    pieces: list[list[int]] = []
    for fl in by_ac.values():
        fl.sort(key=dep_of.get)
        cur: list[int] = []
        for f in fl:
            if cur:
                p = cur[-1]
                chained = leg[p][1] == leg[f][0] and leg[f][2] - leg[p][3] <= 240
                if chained and _fresh_legal(st, [leg[x] for x in cur + [f]]):
                    cur.append(f)
                    continue
                pieces.append(cur)
            cur = [f]
        if cur:
            pieces.append(cur)

    # 3. candidates
    at_station = defaultdict(list)
    for c in range(st.n_crew):
        at_station[int(book.loc[c])].append(c)
    flights_into = defaultdict(list)            # station -> operated flights arriving (deadhead options)
    for f in order:
        flights_into[leg[f][1]].append(f)
    cand = defaultdict(list)                    # piece -> [(crew, ride_flight|None, cost)]
    for pi, pc in enumerate(pieces):
        legs = [leg[f] for f in pc]
        o, dep = legs[0][0], legs[0][2]
        n_direct = 0
        for c in sorted(at_station[o], key=lambda c: (book.is_reserve[c], -book.ready[c])):
            if book.ready[c] <= dep and book.try_legs(c, legs, now):
                cand[pi].append((c, None, costs.reserve_call if book.is_reserve[c] else 10.0))
                n_direct += 1
                if n_direct >= 6:
                    break
        if n_direct < 2:                        # deadhead a crew in on an operated flight
            n_dh = 0
            for g in sorted(flights_into[o], key=lambda g: -leg[g][3]):
                go, _, gdep, garr = leg[g]
                if garr + r.min_crew_connect > dep or gdep < now or g in pc:
                    continue
                for c in at_station[go]:
                    if book.ready[c] <= gdep and book.try_legs(c, legs, now, ride=leg[g]):
                        cand[pi].append((c, g, costs.deadhead + (costs.reserve_call if book.is_reserve[c] else 0)))
                        n_dh += 1
                        break
                if n_dh >= 3:
                    break

    # 4. CP-SAT assignment
    m = cp_model.CpModel()
    y = {}
    by_crew = defaultdict(list)
    for pi, lst in cand.items():
        for k, (c, g, _cost) in enumerate(lst):
            v = m.NewBoolVar(f"y{pi}_{k}")
            y[(pi, k)] = v
            by_crew[c].append((pi, k, g))
    for pi in range(len(pieces)):
        vs = [y[(pi, k)] for k in range(len(cand.get(pi, [])))]
        if vs:
            m.AddAtMostOne(vs)
    for c, lst in by_crew.items():
        m.Add(sum(y[(pi, k)] for pi, k, _ in lst) <= 2)
        for i in range(len(lst)):
            for j in range(i + 1, len(lst)):
                (p1, k1, g1), (p2, k2, g2) = lst[i], lst[j]
                if g1 is not None or g2 is not None or not _pair_legal(book, c, pieces, leg, p1, p2, now):
                    m.AddBoolOr([y[(p1, k1)].Not(), y[(p2, k2)].Not()])
    w_unc = {pi: int(costs.uncovered_flight * len(pc) + sum(st.pax[f] for f in pc) * costs.cancel_per_pax)
             for pi, pc in enumerate(pieces)}
    m.Minimize(sum(int(cand[pi][k][2]) * v for (pi, k), v in y.items())
               - sum(w_unc[pi] * v for (pi, k), v in y.items()))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = 8
    status = solver.StatusName(solver.Solve(m)) if y else "EMPTY"

    plan = CrewPlan(crew_of, defaultdict(list), [], {}, kept=kept, pieces=len(pieces), status=status)
    assigned = set()
    for (pi, k), v in y.items():
        if status in ("OPTIMAL", "FEASIBLE") and solver.Value(v):
            c, g, _ = cand[pi][k]
            for f in pieces[pi]:
                crew_of[f] = c
            assigned.add(pi)
            plan.repaired += len(pieces[pi])
            plan.reserves += int(book.is_reserve[c])
            if g is not None:
                plan.deadheads[g].append(c)
                plan.deadheaded += 1
    # 5. cuts for what nobody could fly
    for pi, pc in enumerate(pieces):
        if pi in assigned:
            continue
        plan.uncovered += pc
        f = pc[0]
        o = leg[f][0]
        earliest = min([book.earliest_new_duty_dep(c) for c in at_station[o] if not book.is_reserve[c]] +
                       [max(now + book._callout(o, now) + r.report_before_dep, book.earliest_new_duty_dep(c))
                        for c in at_station[o] if book.is_reserve[c]] + [10**9])
        earliest = -(-max(earliest, leg[f][2] + 30) // 15) * 15     # at least 30 min later than now planned
        shift = earliest - leg[f][2]
        for x in pc:
            latest = int(st.sched_dep[x]) + max(r.delay_options)
            plan.cuts[x] = leg[x][2] + shift if leg[x][2] + shift <= latest else None
    plan.seconds = time.perf_counter() - t0
    return plan


def _fresh_legal(st: State, legs) -> bool:
    from .network import block_limit, fdp_limit
    report = legs[0][2] - st.r.report_before_dep
    local = report + st.tz[legs[0][0]]
    return (legs[-1][3] + st.r.release_after_arr - report <= fdp_limit(local, len(legs))
            and sum(a - d for _, _, d, a in legs) <= block_limit(local, st.r))


def _pair_legal(book, c, pieces, leg, p1, p2, now) -> bool:
    a, b = (p1, p2) if leg[pieces[p1][0]][2] <= leg[pieces[p2][0]][2] else (p2, p1)
    la, lb = [leg[f] for f in pieces[a]], [leg[f] for f in pieces[b]]
    return la[-1][1] == lb[0][0] and book.try_legs(c, la + lb, now)
