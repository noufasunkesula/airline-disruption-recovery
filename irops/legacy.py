"""Legacy baseline: how a reactive operation recovers, one flight and one phone call at a time.

* Each flight keeps its planned tail; if that tail is not there, a local spare of the same fleet with nothing
  planned for 3 h is swapped in.
* Departure = max(schedule, aircraft ready, crew ready); airport slots are taken first come, first served.
* A crew that is out of position or out of duty time needs a re-assignment from the crew desk. The desk works
  a FIFO queue and completes `legacy_crew_desk_per_hour` re-assignments per hour (system-wide), using free line
  crews at the station or reserves on 2 h call-out.
* A flight whose projected delay exceeds `legacy_cancel_after` is cancelled, together with its return leg when
  the tail's next flight goes straight back.
"""
from __future__ import annotations

from collections import deque

import numpy as np

from .state import SCHEDULED, State


class Legacy:
    name = "legacy"

    def __init__(self, desk_per_hour: int | None = None):
        self.desk_per_hour = desk_per_hour
        self.queue: deque[int] = deque()
        self.queued: set[int] = set()
        self.log: list[dict] = []

    def plan(self, st: State, cap, now: int) -> dict:
        r = st.r
        k_desk = self.desk_per_hour if self.desk_per_hour is not None else r.legacy_crew_desk_per_hour
        if (now // 60) % 24 == r.legacy_reset_hour_utc:
            self.nightly_reset(st, now)
        window = now + r.epoch + 120
        F = np.where((st.status == SCHEDULED) & (st.plan_dep < window))[0]
        F = F[np.argsort(st.plan_dep[F])]
        busy_crew = _next_duty(st, now)
        next_use = _next_aircraft_use(st)
        cancelled = swaps = 0
        for f in F:
            if st.status[f] != SCHEDULED:
                continue
            o = st.orig[f]
            a = st.plan_ac[f]
            if st.ac_loc[a] != o:
                spare = _local_spare(st, f, now, next_use)
                if spare is not None:
                    st.plan_ac[f] = a = spare
                    next_use[spare] = int(st.plan_dep[f])
                    swaps += 1
            if st.ac_loc[a] == o:
                ac_ready = st.ac_ready[a]
            else:                                      # wait for the inbound leg of the same tail
                inb = np.where((st.status == SCHEDULED) & (st.plan_ac == a) & (st.dest == o)
                               & (st.plan_dep < st.plan_dep[f]))[0]
                ac_ready = 10**9 if not len(inb) else int(st.plan_dep[inb].max() + st.block[inb[np.argmax(
                    st.plan_dep[inb])]] + st.turn[f])
            dep = max(int(st.sched_dep[f]), int(ac_ready), now)
            c = st.plan_crew[f]
            crew_ok = False
            if c >= 0 and st.crews.loc[c] == o:
                dep = max(dep, int(st.crews.ready[c]))      # crew connecting late: wait for it
                crew_ok = st.crews.check(c, o, dep, dep + int(st.block[f]))[0]
            elif c >= 0:                                    # crew still on its inbound leg: wait for it
                inb = np.where((st.status == SCHEDULED) & (st.plan_crew == c) & (st.dest == o)
                               & (st.plan_dep < st.plan_dep[f]))[0]
                if len(inb):
                    j = inb[np.argmax(st.plan_dep[inb])]
                    dep = max(dep, int(st.plan_dep[j] + st.block[j]) + r.min_crew_connect)
                    crew_ok = True
            if not crew_ok:
                st.plan_crew[f] = -1
                if f not in self.queued:
                    self.queue.append(f)
                    self.queued.add(f)
            st.plan_dep[f] = max(int(st.plan_dep[f]), dep if dep < 10**8 else int(st.plan_dep[f]))
            if dep - st.sched_dep[f] > r.legacy_cancel_after:
                cancelled += self._cancel_with_return(st, f, now)

        # Crew desk: K re-assignments per hour, oldest request first.
        done, tries = 0, len(self.queue)
        while self.queue and done < k_desk and tries > 0:
            tries -= 1
            f = self.queue.popleft()
            if st.status[f] != SCHEDULED:
                self.queued.discard(f)
                continue
            o, dep = st.orig[f], max(int(st.plan_dep[f]), now)
            arr = dep + int(st.block[f])
            pick = None
            for c in range(st.n_crew):
                if st.crews.loc[c] == o and c not in busy_crew and st.crews.check(c, o, dep, arr, now)[0]:
                    pick = c
                    break
            done += 1                                  # a call is made whether or not it finds someone
            if pick is None:
                self.queue.append(f)
                continue
            st.plan_crew[f] = pick
            busy_crew.add(pick)
            self.queued.discard(f)
        rec = {"now": now, "cancelled": cancelled, "swaps": swaps, "desk_queue": len(self.queue), "seconds": 0.0}
        self.log.append(rec)
        return rec

    def nightly_reset(self, st: State, now: int):
        """Overnight batch re-plan of the next 24 h: re-chain tails and crews greedily from where they are."""
        from .aircraft import _decompose
        F = np.where((st.status == SCHEDULED) & (st.plan_dep < now + 24 * 60))[0]
        F = F[np.argsort(st.plan_dep[F])]
        chosen = [(int(f), max(int(st.plan_dep[f]), now)) for f in F]
        dep_of, ac_of, unassigned = _decompose(st, chosen, now)
        book = st.crews.copy()
        for f in F:
            if f in unassigned:
                continue
            o, d, dep = int(st.orig[f]), int(st.dest[f]), dep_of[f]
            arr = dep + int(st.block[f])
            c = int(st.plan_crew[f])
            if c < 0 or not book.check(c, o, dep, arr, now)[0]:
                c = next((k for k in np.where(book.loc == o)[0] if book.check(k, o, dep, arr, now)[0]), -1)
            st.plan_dep[f], st.plan_ac[f], st.plan_crew[f] = dep, ac_of[f], c
            if c >= 0:
                book.fly(c, o, d, dep, arr)
        self.queue.clear()
        self.queued.clear()

    def _cancel_with_return(self, st: State, f: int, now: int) -> int:
        st.cancel(f, now)
        self.queued.discard(f)
        a = st.plan_ac[f]
        nxt = np.where((st.status == SCHEDULED) & (st.plan_ac == a) & (st.plan_dep > st.plan_dep[f]))[0]
        if len(nxt):
            g = nxt[np.argmin(st.plan_dep[nxt])]
            if st.orig[g] == st.dest[f] and st.dest[g] == st.orig[f]:
                st.cancel(g, now)
                self.queued.discard(g)
                return 2
        return 1


def _next_duty(st: State, now: int) -> set[int]:
    """Line crews with a planned flight in the next 6 h are not free for re-assignment."""
    m = (st.status == SCHEDULED) & (st.plan_dep < now + 360) & (st.plan_crew >= 0)
    return set(st.plan_crew[m].tolist())


def _next_aircraft_use(st: State) -> dict[int, int]:
    m = st.status == SCHEDULED
    nu: dict[int, int] = {}
    for a, d in zip(st.plan_ac[m], st.plan_dep[m], strict=True):
        if d < nu.get(a, 10**12):
            nu[a] = int(d)
    return nu


def _local_spare(st: State, f: int, now: int, next_use: dict[int, int]) -> int | None:
    o, k, dep = st.orig[f], st.fleet[f], int(st.plan_dep[f])
    cands = np.where((st.ac_loc == o) & (st.fleet_of_ac == k) & (st.ac_ready <= max(dep, now) + 60))[0]
    for a in cands:
        if next_use.get(a, 10**12) > max(dep, now) + 180:
            return int(a)
    return None
