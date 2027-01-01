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
        self.hotel_desk_fails: set[int] = set()            # flights whose crew was legal on paper, not after hotel time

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
        # Crew accommodation (irops/hotel.py). Off unless a HotelDesk is attached.
        self.hotel = None                       # shared, never copied
        self.aware = False                      # does this book's legality count rest hotel to hotel?
        self.base = loc.copy()                  # where each crew rests at home (no hotel)
        self.in_hotel = np.zeros(n, bool)
        self.rest_need = np.full(n, -1)         # release -> report minutes of the current rest, -1 not set
        self.hotel_tier = np.full(n, -1)
        self.occ = np.zeros(len(tz), int)       # crews checked in per station
        self.project_rooms = True               # count crews releasing first when estimating a room tier

    _SHARED = ("tz", "is_reserve", "base")

    def copy(self, aware: bool | None = None) -> CrewBook:
        b = CrewBook.__new__(CrewBook)
        b.__dict__.update({k: (v.copy() if isinstance(v, np.ndarray) and k not in self._SHARED else v)
                           for k, v in self.__dict__.items()})
        if aware is not None:
            b.aware = aware
        return b

    # ------------------------------------------------------------------ crew accommodation
    def attach_hotel(self, desk):
        self.hotel, self.aware = desk, True

    def _rest_req(self, c: int) -> int:
        """Minutes from release to the next report for c's current rest."""
        if not self.aware or self.hotel is None or self.loc[c] == self.base[c]:
            return self.r.min_rest
        if self.rest_need[c] >= 0:
            return int(self.rest_need[c])
        s = int(self.loc[c])
        return self.hotel.rest_needed(s, int(self.release[c]), self.occ_at_release(c))[0]

    def occ_at_release(self, c: int) -> int:
        """Rooms taken at c's station when c gets to the desk: crews already checked in, plus crews heading
        there (or waiting to check in) who release first and so take a room before c. Without the second
        part a late inbound crew is planned as if it gets the contract hotel that earlier crews have filled."""
        s = int(self.loc[c])
        if not self.project_rooms:
            return int(self.occ[s])
        ahead = ((self.loc == s) & (self.base != s) & ~self.in_hotel & (self.rest_need < 0)
                 & (self.report >= 0) & (self.release < self.release[c]))
        return int(self.occ[s] + ahead.sum())

    def _callout(self, s: int, now: int) -> int:
        if not self.aware or self.hotel is None:
            return self.r.reserve_callout
        return self.hotel.callout(s, now)

    def check_in(self, now: int) -> int:
        """Crews whose duty has ended away from base check in at the hotel, in release order (first come,
        first served). Their room tier, and so their real rest, is fixed at that moment. Live book only."""
        if self.hotel is None:
            return 0
        due = np.where((self.report >= 0) & ~self.in_hotel & (now - self.release > MAX_DUTY_GAP)
                       & (self.loc != self.base) & (self.rest_need < 0))[0]
        for c in due[np.argsort(self.release[due], kind="stable")]:
            s = int(self.loc[c])
            need, tier = self.hotel.rest_needed(s, int(self.release[c]), int(self.occ[s]))
            self.in_hotel[c], self.rest_need[c], self.hotel_tier[c] = True, need, tier
            self.occ[s] += 1
            self.hotel.check_ins[tier] += 1
            self.hotel.peak_load[s] = max(self.hotel.peak_load[s], self.occ[s] / self.hotel.rooms[s])
        return len(due)

    def check_flat(self, c: int, orig: int, dep: int, arr: int, now: int | None = None) -> tuple[bool, str]:
        """The same check under the flat 10 h rule, ignoring hotels and transport."""
        aware, self.aware = self.aware, False
        try:
            return self.check(c, orig, dep, arr, now)
        finally:
            self.aware = aware

    def _duty_if_flying(self, c: int, dep: int):
        """(report, block_so_far, legs_so_far) of the duty c would be on at dep, or (None, 0, 0) if resting."""
        r = self.r
        if self.report[c] >= 0 and dep - self.release[c] <= MAX_DUTY_GAP:
            return int(self.report[c]), int(self.block[c]), int(self.legs[c])
        rest = max(self.rest_until[c], self.release[c] + self._rest_req(c) if self.report[c] >= 0 else -10**6)
        report = dep - r.report_before_dep
        return (None, 0, 0) if report < rest else (report, 0, 0)

    def earliest_new_duty_dep(self, c: int) -> int:
        """Earliest departure at which c could start a fresh duty."""
        rest = max(self.rest_until[c], self.release[c] + self._rest_req(c) if self.report[c] >= 0 else -10**6)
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
        if self.is_reserve[c] and new_duty and now is not None and report < now + self._callout(orig, now):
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
                self.rest_until[c] = self.release[c] + self._rest_req(c)
            if self.in_hotel[c]:                # check out
                self.occ[self.loc[c]] -= 1
                self.in_hotel[c] = False
            self.rest_need[c] = self.hotel_tier[c] = -1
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
                 self.rest_until[c], self.station[c], self.reserve_calls, self.deadheads,
                 self.in_hotel[c], self.rest_need[c], self.hotel_tier[c], self.occ.copy())
        ok = True
        try:
            if ride is not None:
                o, d, dep, arr = ride
                if self.loc[c] != o or self.ready[c] > dep or self._duty_if_flying(c, dep)[0] is None:
                    return False
                if self.is_reserve[c] and self.report[c] < 0 and dep - self.r.report_before_dep < now + self._callout(o, now):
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
             self.rest_until[c], self.station[c], self.reserve_calls, self.deadheads,
             self.in_hotel[c], self.rest_need[c], self.hotel_tier[c], self.occ) = saved
