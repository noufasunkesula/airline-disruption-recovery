"""The integrated recovery policy, run every epoch: aircraft MILP <-> crew CP-SAT loop, then the plan guard.

The steps are plain functions so the same code runs in the local replay (Optimizer.plan) and as separate
Step Functions states on AWS (services/handlers.py): solve aircraft -> solve crew -> [loop with cuts] -> guard
-> commit.
"""
from __future__ import annotations

import time

from . import aircraft, crew, guard
from .state import SCHEDULED, State


def merge_cuts(cuts: dict, new: dict) -> dict:
    out = dict(cuts)
    for f, v in new.items():
        old = out.get(f, 0)
        out[f] = None if v is None or old is None else max(v, old or 0)
    return out


def needs_another_round(st: State, ap, cp, now: int, prev_uncovered: int | None, rounds_done: int) -> bool:
    """Loop again only for uncovered flights departing soon, and only while the loop keeps improving."""
    if rounds_done >= st.r.crew_feedback_rounds:
        return False
    near = [f for f in cp.uncovered if ap.dep[f] < now + st.r.feedback_window]
    return bool(near) and (prev_uncovered is None or len(cp.uncovered) < prev_uncovered)


def commit(st: State, cap, now: int, ap, cp, cuts: dict, aware: bool | None = None) -> dict:
    """Guard the final plan, then write it into the live state. Returns a summary record."""
    r = st.r
    uncovered = set(cp.uncovered)
    # A crewless leg cannot fly, so the later legs of the same tail lose their aircraft: defer them to the next
    # hour's re-plan rather than publish a broken rotation (the guard's G1 would catch it anyway).
    deferred: set[int] = set()
    for f in sorted(uncovered, key=ap.dep.get):
        a, t = ap.ac[f], ap.dep[f]
        deferred |= {g for g, d in ap.dep.items() if ap.ac[g] == a and d > t and g not in uncovered}
    dep_of = {f: d for f, d in ap.dep.items() if f not in uncovered and f not in deferred}
    crew_of = {f: cp.crew_of[f] for f in dep_of if f in cp.crew_of}
    violations = guard.check(st, cap, now, dep_of, ap.ac, crew_of, cp.deadheads, aware)
    horizon_end = now + r.epoch
    held = 0
    for f in ap.flights:
        if st.status[f] != SCHEDULED:
            continue
        if f in deferred:
            st.plan_dep[f] = max(int(st.plan_dep[f]), horizon_end, ap.dep[f])
        elif f in dep_of and f not in violations:
            st.plan_dep[f], st.plan_ac[f], st.plan_crew[f] = dep_of[f], ap.ac[f], crew_of[f]
        elif f in violations:
            st.plan_dep[f] = max(int(st.plan_dep[f]), horizon_end)         # hold: re-plan next hour
            st.reason[int(f)] = f"held by plan guard: {violations[f]}"
            held += 1
        elif st.plan_dep[f] < horizon_end or cuts.get(f, 0) is None:
            st.cancel(f, now, _why_cancelled(st, cap, now, f, f in uncovered or cuts.get(f, 0) is None))
        else:
            st.plan_dep[f] = max(int(st.plan_dep[f]), cuts.get(f) or 0)   # tentative: decided later
    st.deadheads = {g: cs for g, cs in cp.deadheads.items() if g in dep_of}
    return {
        "now": now, "flights": len(ap.flights), "flown": len(dep_of), "cancel_planned": len(ap.cancelled),
        "shortfall": ap.shortfall, "kept": cp.kept, "repaired": cp.repaired, "reserves": cp.reserves,
        "deadheads": cp.deadheaded, "uncovered": len(cp.uncovered), "violations": len(violations), "held": held,
        "deferred": len(deferred),
        "ac_status": ap.status, "crew_status": cp.status, "n_vars": ap.n_vars, "objective": ap.objective,
        "violation_detail": {int(f): v for f, v in list(violations.items())[:20]},
    }


def _why_cancelled(st: State, cap, now: int, f: int, crew_reason: bool) -> str:
    """Plain-language reason, grounded in the numbers the solver saw."""
    if crew_reason:
        return f"no legal crew could reach {st.airports[st.orig[f]]} in time (duty/rest limits); reserves exhausted"
    worst = None
    for a, h in ((st.orig[f], int(st.sched_dep[f]) // 60), (st.dest[f], (int(st.sched_dep[f]) + int(st.block[f])) // 60)):
        slots = cap.forecast(a, h, now, st.r.forecast_exact)
        peak = int(getattr(cap, "base", cap).peak[a]) if hasattr(getattr(cap, "base", cap), "peak") else slots
        if worst is None or slots / max(peak, 1) < worst[0]:
            worst = (slots / max(peak, 1), st.airports[a], h % 24, slots, peak)
    if worst and worst[0] < 0.7:
        return (f"airport throughput: {worst[1]} had {worst[3]} slots/h at {worst[2]:02d}Z (normal {worst[4]}); "
                "the network plan cancelled the lowest-value flights and kept aircraft positioned for recovery")
    return "network plan: no aircraft could be positioned for it within the 6 h delay limit"


class Optimizer:
    name = "optimizer"

    def __init__(self, ac_time_limit: float = 30.0, crew_time_limit: float = 10.0, hotel_aware: bool | None = None):
        """hotel_aware=False plans with the flat 10 h rest rule even when the world has hotels (the old plan)."""
        self.ac_time_limit, self.crew_time_limit, self.aware = ac_time_limit, crew_time_limit, hotel_aware
        self.log: list[dict] = []

    def plan(self, st: State, cap, now: int) -> dict:
        t0 = time.perf_counter()
        cuts: dict = {}
        rounds = []
        prev = None
        while True:
            ap = aircraft.solve(st, cap, now, cuts, self.ac_time_limit)
            cp = crew.solve(st, ap.dep, ap.ac, now, self.crew_time_limit, self.aware)
            rounds.append((ap, cp))
            if not needs_another_round(st, ap, cp, now, prev, len(rounds)):
                break
            prev = len(cp.uncovered)
            cuts = merge_cuts(cuts, cp.cuts)
        ap, cp = rounds[-1]
        rec = commit(st, cap, now, ap, cp, cuts, self.aware)
        rec.pop("violation_detail")
        rec |= {"rounds": len(rounds), "ac_seconds": round(sum(a.seconds for a, _ in rounds), 2),
                "crew_seconds": round(sum(c.seconds for _, c in rounds), 2),
                "seconds": round(time.perf_counter() - t0, 2)}
        self.log.append(rec)
        return rec
