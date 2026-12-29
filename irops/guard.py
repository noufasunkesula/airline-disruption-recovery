"""Plan guard: deterministic checks on every plan before it is published. The optimiser proposes; this approves.

A flight that fails any check is held (not released to operations this hour) and the violation is logged.
Checks:
  G1 aircraft continuity: each tail's planned legs chain station to station with the minimum turn
  G2 crew legality: each crew's planned legs pass the duty, block, rest, connection and position rules
     (hotel-aware plans count rest from hotel to hotel: room tier, transport, 8 h sleep; see hotel.py)
  G3 airport throughput: planned movements per airport-hour within the forecast slots
  G4 no early departures: never before the published schedule
  G5 bounded delay: never more than the maximum delay option
  G6 every flown flight has a crew
"""
from __future__ import annotations

from collections import defaultdict

from .state import State


def check(st: State, cap, now: int, dep_of: dict, ac_of: dict, crew_of: dict, deadheads: dict,
          aware: bool | None = None) -> dict[int, str]:
    r = st.r
    bad: dict[int, str] = {}
    order = sorted(dep_of, key=dep_of.get)
    # G4, G5, G6
    for f in order:
        if dep_of[f] < st.sched_dep[f]:
            bad[f] = "G4 early departure"
        elif dep_of[f] - st.sched_dep[f] > max(r.delay_options):
            bad[f] = "G5 delay beyond limit"
        elif crew_of.get(f, -1) < 0:
            bad[f] = "G6 no crew"
    # G1 aircraft continuity (from the aircraft's live position)
    loc = {a: (int(st.ac_loc[a]), max(int(st.ac_ready[a]), now)) for a in set(ac_of.values())}
    for f in order:
        a = ac_of[f]
        where, ready = loc[a]
        if where != st.orig[f] or ready > dep_of[f]:
            bad.setdefault(f, "G1 aircraft not at station")
        loc[a] = (int(st.dest[f]), dep_of[f] + int(st.block[f]) + int(st.turn[f]))
    # G2 crew legality, replayed on a copy of the crew book (deadheads included)
    book = st.crews.copy(aware)
    rides = defaultdict(list)
    for g, cs in deadheads.items():
        for c in cs:
            rides[g].append(c)
    for f in order:
        dep, arr = dep_of[f], dep_of[f] + int(st.block[f])
        o, d = int(st.orig[f]), int(st.dest[f])
        c = crew_of.get(f, -1)
        if c >= 0:
            ok, why = book.check(c, o, dep, arr, now)
            if ok:
                book.fly(c, o, d, dep, arr)
            else:
                bad.setdefault(f, f"G2 crew {why}")
        for rc in rides.get(f, []):
            if book.loc[rc] == o and book.ready[rc] <= dep:
                book.ride(rc, o, d, dep, arr)
    # G3 throughput
    use = defaultdict(list)
    for f in order:
        use[(int(st.orig[f]), dep_of[f] // 60)].append(f)
        use[(int(st.dest[f]), (dep_of[f] + int(st.block[f])) // 60)].append(f)
    for (a, h), fl in use.items():
        free = cap.forecast(a, h, now, r.forecast_exact) - st.used[(a, h)]
        for f in fl[max(free, 0):]:
            bad.setdefault(f, "G3 airport slots exceeded")
    return bad
