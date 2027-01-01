"""Crew accommodation: hotel rooms, ground transport and rest counted from hotel to hotel.

A crew released away from its base needs a hotel room. Under 14 CFR 117.25 its 10 h rest must include an
8 h uninterrupted sleep opportunity, so the time spent on the hotel shuttle and at the front desk comes out of
the rest. In normal weather that fits inside 10 h. In a snowstorm, with the contract hotel full, it does not:

    rest needed = max(10 h, 8 h sleep + check-in + transport to the hotel + transport back)

Each station has three tiers of rooms:
    0 contract hotel   rooms sized to the normal schedule (+15 %), normal transport
    1 overflow hotel   the same number again, twice as far
    2 walked           no room nearby: the crew waits for scheduling to find one, three times as far
Transport time grows with the storm. The storm signal is the same exogenous airport-throughput ratio the
aircraft model uses (other airlines' completion rate at that airport and hour), taken at its worst over the
last few hours: when delayed flights finally land after midnight the airport looks back to normal for an
hour, but the roads are still snowed in.

Rooms and transport times are modelled, not measured: there is no public data on airline hotel contracts.
The rule they feed (sleep opportunity inside the rest period) is the real one.
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np

from .config import DEFAULT

MAX_DUTY_GAP = 240  # same as state.MAX_DUTY_GAP: a crew idle longer than this is off duty


def road_ratio(row: np.ndarray, h: int, memory_h: int) -> float:
    """Road conditions as a throughput ratio: the airport's worst hour from h - memory_h to h.
    row is one airport's hourly ratio, h the hour index into it (clamped to the row)."""
    h = min(max(h, 0), len(row) - 1)
    return float(row[max(0, h - memory_h):h + 1].min())


class HotelDesk:
    def __init__(self, rooms: np.ndarray, transport: np.ndarray, ratio_of, rules=DEFAULT.rules):
        """rooms[s], transport[s]: contract rooms and normal one-way minutes per station index.
        ratio_of(s, hour) -> airport throughput ratio in [0, 1] (1 = normal operations)."""
        self.rooms, self.transport, self.ratio_of, self.r = rooms, transport, ratio_of, rules
        self.check_ins = np.zeros(3, int)          # check-ins per tier (live book only)
        self.peak_load = np.zeros(len(rooms))      # highest occupancy / contract rooms seen per station

    @classmethod
    def build(cls, net, st, cap, rules=DEFAULT.rules) -> HotelDesk:
        """Size each station's contract room block to the normal schedule's busiest night, plus a buffer."""
        f = net.flights.sort_values("sched_dep")
        base = dict(zip(net.crews.crew_id, net.crews.station, strict=True))
        nights = defaultdict(int)                  # (station, date) -> crews resting there away from base
        pre_storm = sorted(f.date.unique())[:2]
        for c, g in f[f.date.isin(pre_storm)].groupby("crew_id"):
            arr, dest, nxt = g.sched_arr.to_numpy(), g.dest.to_numpy(), g.sched_dep.to_numpy()
            dates = g.date.to_numpy()
            for i in range(len(g)):
                last = i == len(g) - 1
                if (last or nxt[i + 1] - arr[i] > MAX_DUTY_GAP) and dest[i] != base.get(c):
                    nights[(dest[i], dates[i])] += 1
        peak = defaultdict(int)
        for (s, _d), n in nights.items():
            peak[s] = max(peak[s], n)
        rooms = np.array([max(rules.min_rooms, int(np.ceil(peak[a] * (1 + rules.room_buffer))))
                          for a in st.airports])
        hubs = set(net.hubs)
        transport = np.array([rules.transport_hub if a in hubs else rules.transport_other for a in st.airports])

        def ratio_of(s, hour, _cap=cap):
            ratio = getattr(_cap, "ratio", None)
            if ratio is None:
                return 1.0
            return road_ratio(ratio[s], hour - _cap.hour0, rules.road_memory_h)
        return cls(rooms, transport, ratio_of, rules)

    def one_way(self, s: int, t: int, tier: int) -> int:
        """Shuttle minutes from the airport to the hotel at station s, time t (UTC minutes), for a room tier."""
        r = self.r
        weather = 1.0 + r.storm_road_factor * (1.0 - self.ratio_of(s, t // 60))
        mult = (1.0, r.overflow_transport_mult, r.walked_transport_mult)[tier]
        return int(self.transport[s] * weather * mult + 0.5)

    def tier_for(self, s: int, occupied: int) -> int:
        if occupied < self.rooms[s]:
            return 0
        return 1 if occupied < 2 * self.rooms[s] else 2

    def rest_needed(self, s: int, release: int, occupied: int) -> tuple[int, int]:
        """(minutes from release to the next report, tier) for a crew resting at station s."""
        r = self.r
        tier = self.tier_for(s, occupied)
        t = self.one_way(s, release, tier)
        wait = r.walked_wait if tier == 2 else 0
        return max(r.min_rest, wait + t + r.hotel_checkin + r.sleep_opportunity + t), tier

    def callout(self, s: int, now: int) -> int:
        """Reserve call-out: the normal notice plus the extra drive time in bad weather."""
        return self.r.reserve_callout + self.one_way(s, now, 0) - int(self.transport[s])
