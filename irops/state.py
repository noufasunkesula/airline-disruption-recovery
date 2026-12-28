"""Live operational state of the airline: flights, aircraft, crews and slot usage.

Everything is plain numpy arrays indexed by flight / aircraft / crew so that one replay of nine days with an
hourly re-plan stays fast. Times are UTC minutes since data.EPOCH.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from .config import DEFAULT
from .network import Network, block_limit, fdp_limit

SCHEDULED, DEPARTED, CANCELLED = 0, 1, 3
MAX_DUTY_GAP = 240  # a crew idle longer than this is released to rest


class State:
    def __init__(self, net: Network, cfg=DEFAULT):
        self.cfg, self.r = cfg, cfg.rules
        f = net.flights
        self.n = len(f)
        self.airports = sorted(set(f.orig) | set(f.dest))
        self.ap = {a: i for i, a in enumerate(self.airports)}
        self.tz = np.array([net.tz[a] for a in self.airports])
        self.orig = f.orig.map(self.ap).to_numpy()
        self.dest = f.dest.map(self.ap).to_numpy()
        self.sched_dep = f.sched_dep.to_numpy()
        self.block = f.block.to_numpy()
        self.date = f.date.to_numpy()
        self.flight_no = f.flight_no.to_numpy()
        self.ac_names = net.aircraft.aircraft.to_list()
        ac_idx = {a: i for i, a in enumerate(self.ac_names)}
        self.fleet_of_ac = (net.aircraft.fleet == "wide").astype(int).to_numpy()
        self.fleet = (f.fleet == "wide").astype(int).to_numpy()
        self.turn = np.where(self.fleet == 1, self.r.turn_min["wide"], self.r.turn_min["narrow"])
        self.orig_ac = f.aircraft.map(ac_idx).to_numpy()
        pax_on = np.zeros(self.n, int)
        np.add.at(pax_on, net.pax.leg1.to_numpy(), net.pax["count"].to_numpy())
        l2 = net.pax[net.pax.leg2 >= 0]
        np.add.at(pax_on, l2.leg2.to_numpy(), l2["count"].to_numpy())
        self.pax = pax_on
        self.seats = f.seats.to_numpy()

        # Crews: line crews then reserves, one index space.
        n_line = int(f.crew_id.max()) + 1
        self.n_line = n_line
        res = net.reserves
        self.n_crew = n_line + len(res)
        self.is_reserve = np.r_[np.zeros(n_line, bool), np.ones(len(res), bool)]
        self.crew_names = [f"C{i:04d}" for i in range(n_line)] + res.crew_id.to_list()
        self.orig_crew = f.crew_id.to_numpy().copy()

        # --- mutable state ---
        self.status = np.zeros(self.n, int)
        self.plan_dep = self.sched_dep.copy()
        self.plan_ac = self.orig_ac.copy()
        self.plan_crew = self.orig_crew.copy()
        self.deadheads: dict[int, list[int]] = defaultdict(list)    # flight -> crews riding as passengers
        self.act_dep = np.full(self.n, -1)
        self.act_arr = np.full(self.n, -1)
        self.cancel_time = np.full(self.n, -1)
        self.reason: dict[int, str] = {}                                 # flight -> why cancelled / held
        self.fly_ac = np.full(self.n, -1)
        self.fly_crew = np.full(self.n, -1)

        first = f.groupby("aircraft").first()
        self.ac_loc = np.array([self.ap[first.at[a, "orig"]] for a in self.ac_names])
        self.ac_ready = np.array([int(first.at[a, "sched_dep"]) - 60 for a in self.ac_names])

        cr_first = f.groupby("crew_id").first()
        self.hubs = [self.ap[h] for h in net.hubs]
        loc = np.r_[[self.ap[cr_first.at[c, "orig"]] for c in range(n_line)], res.base.map(self.ap).to_numpy()]
        ready = np.r_[[int(cr_first.at[c, "sched_dep"]) - 90 for c in range(n_line)], res.available_from.to_numpy()]
        self.crews = CrewBook(loc.astype(int), ready.astype(int), self.is_reserve, self.tz, self.r)
        self.used = defaultdict(int)                       # (airport, hour) -> movements executed/reserved

    # ------------------------------------------------------------------ helpers
    def arr_of(self, f: int, dep: int) -> int:
        return dep + int(self.block[f])

    def slot_free(self, cap, f: int, dep: int) -> bool:
        a_h = (self.orig[f], dep // 60)
        b_h = (self.dest[f], self.arr_of(f, dep) // 60)
        return self.used[a_h] < cap.true(*a_h) and self.used[b_h] < cap.true(*b_h)

    def take_slot(self, f: int, dep: int):
        self.used[(self.orig[f], dep // 60)] += 1
        self.used[(self.dest[f], self.arr_of(f, dep) // 60)] += 1

    def cancel(self, f: int, now: int, reason: str = ""):
        if self.status[f] == SCHEDULED:
            self.status[f] = CANCELLED
            self.cancel_time[f] = now
            if reason:
                self.reason[int(f)] = reason
            self.deadheads.pop(f, None)


class CrewBook:
    """Duty state of every crew, with the legality rules. Cheap to copy for what-if simulation."""

    def __init__(self, loc, ready, is_reserve, tz, rules):
        n = len(loc)
        self.loc, self.ready, self.is_reserve, self.tz, self.r = loc, ready, is_reserve, tz, rules
        self.report = np.full(n, -1)            # -1: off duty
        self.release = np.full(n, -10**6)       # last release from duty (arr + 15)
        self.block = np.zeros(n, int)
        self.legs = np.zeros(n, int)
        self.rest_until = np.full(n, -10**6)
        self.station = np.zeros(n, int)         # report station of the current duty
        self.reserve_calls = 0
        self.deadheads = 0

    def copy(self) -> "CrewBook":
        b = CrewBook.__new__(CrewBook)
        b.__dict__.update({k: (v.copy() if isinstance(v, np.ndarray) and k != "tz" and k != "is_reserve" else v)
                           for k, v in self.__dict__.items()})
        return b

    def _duty_if_flying(self, c: int, dep: int):
        """(report, block_so_far, legs_so_far) of the duty c would be on at dep, or (None, 0, 0) if resting."""
        r = self.r
        if self.report[c] >= 0 and dep - self.release[c] <= MAX_DUTY_GAP:
            return int(self.report[c]), int(self.block[c]), int(self.legs[c])
        rest = max(self.rest_until[c], self.release[c] + r.min_rest if self.report[c] >= 0 else -10**6)
        report = dep - r.report_before_dep
        return (None, 0, 0) if report < rest else (report, 0, 0)

    def earliest_new_duty_dep(self, c: int) -> int:
        """Earliest departure at which c could start a fresh duty."""
        rest = max(self.rest_until[c], self.release[c] + self.r.min_rest if self.report[c] >= 0 else -10**6)
        return int(max(self.ready[c], rest + self.r.report_before_dep))

    def check(self, c: int, orig: int, dep: int, arr: int, now: int | None = None) -> tuple[bool, str]:
        r = self.r
        if self.loc[c] != orig:
            return False, "position"
        if self.ready[c] > dep:
            return False, "connection"
        report, block, legs = self._duty_if_flying(c, dep)
        if report is None:
            return False, "rest"
        new_duty = report != self.report[c]
        if self.is_reserve[c] and new_duty and now is not None and report < now + r.reserve_callout:
            return False, "callout"
        local = report + self.tz[orig if new_duty else self.station[c]]
        if arr + r.release_after_arr - report > fdp_limit(local, legs + 1):
            return False, "duty"
        if block + (arr - dep) > block_limit(local, r):
            return False, "block"
        return True, "ok"

    def _start(self, c, orig, dep):
        report, block, legs = self._duty_if_flying(c, dep)
        if report is None or report != self.report[c]:
            if self.report[c] >= 0:
                self.rest_until[c] = self.release[c] + self.r.min_rest
            report, block, legs = dep - self.r.report_before_dep, 0, 0
            self.station[c] = orig
            if self.is_reserve[c]:
                self.reserve_calls += 1
        return report, block, legs

    def fly(self, c: int, orig: int, dest: int, dep: int, arr: int):
        report, block, legs = self._start(c, orig, dep)
        self.report[c], self.block[c], self.legs[c] = report, block + (arr - dep), legs + 1
        self.release[c] = arr + self.r.release_after_arr
        self.loc[c], self.ready[c] = dest, arr + self.r.min_crew_connect

    def ride(self, c: int, orig: int, dest: int, dep: int, arr: int):
        """Deadhead as a passenger: the duty clock runs, no block time, no leg."""
        report, block, legs = self._start(c, orig, dep)
        self.report[c], self.block[c], self.legs[c] = report, block, legs
        self.release[c] = arr + self.r.release_after_arr
        self.loc[c], self.ready[c] = dest, arr + self.r.min_crew_connect
        self.deadheads += 1

    def try_legs(self, c: int, legs: list[tuple[int, int, int, int]], now: int, ride: tuple | None = None) -> bool:
        """Would c legally fly these legs [(orig, dest, dep, arr)] (after an optional deadhead ride)?"""
        saved = (self.loc[c], self.ready[c], self.report[c], self.release[c], self.block[c], self.legs[c],
                 self.rest_until[c], self.station[c], self.reserve_calls, self.deadheads)
        ok = True
        try:
            if ride is not None:
                o, d, dep, arr = ride
                if self.loc[c] != o or self.ready[c] > dep or self._duty_if_flying(c, dep)[0] is None:
                    return False
                if self.is_reserve[c] and self.report[c] < 0 and dep - self.r.report_before_dep < now + self.r.reserve_callout:
                    return False
                self.ride(c, o, d, dep, arr)
            for o, d, dep, arr in legs:
                if not self.check(c, o, dep, arr, now)[0]:
                    ok = False
                    break
                self.fly(c, o, d, dep, arr)
            return ok
        finally:
            (self.loc[c], self.ready[c], self.report[c], self.release[c], self.block[c], self.legs[c],
             self.rest_until[c], self.station[c], self.reserve_calls, self.deadheads) = saved
