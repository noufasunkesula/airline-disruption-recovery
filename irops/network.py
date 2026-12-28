"""The airline as a network: fleet, crew pairings and passenger itineraries built on the real schedule.

BTS gives real flights, tails and times. It does not publish aircraft types, crew rosters or passenger bookings,
so those are generated deterministically from the schedule:
  * fleet type from the longest stage a tail flies (widebody if it flies > 3,000 mi),
  * crew duties by cutting each tail's day into legal duty periods (Part 117-inspired limits) and chaining
    duties across days through 10 h rest at the station where a crew ended,
  * passengers at 85% load factor, with 35% of hub-bound passengers connecting onward within 40-180 min.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import DEFAULT, Config

# Max flight duty period (hours) by local report hour and number of legs (1..7+), after Part 117 Table B.
_FDP_ROWS = [
    (0, 4, [9, 9, 9, 9, 9, 9, 9]), (4, 5, [10, 10, 10, 10, 9, 9, 9]),
    (5, 6, [12, 12, 12, 12, 11.5, 11, 10.5]), (6, 7, [13, 13, 12, 12, 11.5, 11, 10.5]),
    (7, 12, [14, 14, 13, 13, 12.5, 12, 11.5]), (12, 13, [13, 13, 13, 13, 12.5, 12, 11.5]),
    (13, 17, [12, 12, 12, 12, 11.5, 11, 10.5]), (17, 22, [12, 12, 11, 11, 10, 9, 9]),
    (22, 23, [11, 11, 10, 10, 9, 9, 9]), (23, 24, [10, 10, 10, 9, 9, 9, 9]),
]


def fdp_limit(report_local_min: int, legs: int) -> int:
    h = (report_local_min // 60) % 24
    for lo, hi, row in _FDP_ROWS:
        if lo <= h < hi:
            return int(row[min(max(legs, 1), 7) - 1] * 60)
    raise ValueError(h)


def block_limit(report_local_min: int, rules=DEFAULT.rules) -> int:
    h = (report_local_min // 60) % 24
    return rules.max_block_day if 5 <= h < 20 else rules.max_block_night


def duty_legal(report: int, legs: list[tuple[int, int]], tz_off: int, rules=DEFAULT.rules) -> bool:
    """report: UTC minute; legs: [(dep, arr)] UTC minutes in order; tz_off: report station offset."""
    if not legs:
        return True
    local = report + tz_off
    release = legs[-1][1] + rules.release_after_arr
    block = sum(a - d for d, a in legs)
    return release - report <= fdp_limit(local, len(legs)) and block <= block_limit(local, rules)


@dataclass
class Network:
    flights: pd.DataFrame      # schedule + fleet, seats, crew_id, duty_id
    aircraft: pd.DataFrame     # aircraft, fleet, base position
    crews: pd.DataFrame        # crew_id, start station, available_from
    reserves: pd.DataFrame     # crew_id, base, available_from (reserve pool)
    pax: pd.DataFrame          # gid, leg1, leg2, count, orig, dest, sched_arr
    hubs: list[str]
    tz: dict[str, int]


def _fleet(flights: pd.DataFrame, rules) -> pd.DataFrame:
    mx = flights.groupby("aircraft").distance.max()
    fleet = np.where(mx > rules.wide_if_distance_over, "wide", "narrow")
    first = flights.sort_values("sched_dep").groupby("aircraft").orig.first()
    return pd.DataFrame({"aircraft": mx.index, "fleet": fleet, "base": first.reindex(mx.index).values})


def _crew_plan(f: pd.DataFrame, tz: dict[str, int], rules) -> tuple[np.ndarray, np.ndarray, pd.DataFrame]:
    """Cut each tail-day into legal duties and chain duties across days through rest."""
    crew_of = np.full(len(f), -1)
    duty_of = np.full(len(f), -1)
    duties = []  # (orig, report, release, idx list)
    for (_, _), g in f.groupby(["aircraft", "date"], sort=False):
        idx = g.index.to_list()
        cur: list[int] = []
        for i in idx:
            cand = cur + [i]
            report = f.at[cand[0], "sched_dep"] - rules.report_before_dep
            legs = [(f.at[j, "sched_dep"], f.at[j, "sched_arr"]) for j in cand]
            connected = not cur or f.at[cur[-1], "dest"] == f.at[i, "orig"]
            if connected and duty_legal(report, legs, tz[f.at[cand[0], "orig"]], rules):
                cur = cand
            else:
                if cur:
                    duties.append(cur)
                cur = [i]
        if cur:
            duties.append(cur)
    duties.sort(key=lambda d: f.at[d[0], "sched_dep"])
    # Chain duties to crews: reuse a rested crew at the report station, else a new crew starts there.
    free: dict[str, list[tuple[int, int]]] = {}
    crews = []
    for k, d in enumerate(duties):
        st = f.at[d[0], "orig"]
        report = f.at[d[0], "sched_dep"] - rules.report_before_dep
        pool = free.setdefault(st, [])
        pick = next((p for p in sorted(pool) if p[0] <= report), None)
        if pick is not None:
            pool.remove(pick)
            cid = pick[1]
        else:
            cid = len(crews)
            crews.append((cid, st, report))
        crew_of[d] = cid
        duty_of[d] = k
        end = f.at[d[-1], "dest"]
        free.setdefault(end, []).append((f.at[d[-1], "sched_arr"] + rules.release_after_arr + rules.min_rest, cid))
    return crew_of, duty_of, pd.DataFrame(crews, columns=["crew_id", "station", "available_from"])


def _passengers(f: pd.DataFrame, hubs: set[str], rules, rng) -> pd.DataFrame:
    cap = np.round(f.seats.values * rules.load_factor).astype(int)
    remaining = cap.copy()
    by_orig = {a: g[["sched_dep", "dest"]] for a, g in f.groupby("orig")}
    groups = []
    for i in rng.permutation(len(f)):
        if f.dest.iat[i] not in hubs:
            continue
        arr, o = f.sched_arr.iat[i], f.orig.iat[i]
        out = by_orig.get(f.dest.iat[i])
        if out is None:
            continue
        w = out[(out.sched_dep >= arr + rules.min_pax_connect) & (out.sched_dep <= arr + 180) & (out.dest != o)]
        if w.empty:
            continue
        want = int(remaining[i] * rules.connect_share)
        for j in rng.choice(w.index.values, size=min(3, len(w)), replace=False):
            n = min(want // 3 + 1, remaining[j], remaining[i])
            if n > 0:
                groups.append((i, j, n))
                remaining[i] -= n
                remaining[j] -= n
    rows = [(i, j, n, f.orig.iat[i], f.dest.iat[j], f.sched_arr.iat[j]) for i, j, n in groups]
    rows += [(i, -1, int(remaining[i]), f.orig.iat[i], f.dest.iat[i], f.sched_arr.iat[i])
             for i in range(len(f)) if remaining[i] > 0]
    pax = pd.DataFrame(rows, columns=["leg1", "leg2", "count", "orig", "dest", "sched_arr"])
    pax.insert(0, "gid", np.arange(len(pax)))
    return pax


def build(schedule: pd.DataFrame, tz: dict[str, int], start: str, end: str, cfg: Config = DEFAULT,
          seed: int = 7) -> Network:
    r = cfg.rules
    f = schedule[schedule.date.between(start, end)].sort_values("sched_dep").reset_index(drop=True)
    f["flight_id"] = np.arange(len(f))
    ac = _fleet(f, r)
    f = f.merge(ac[["aircraft", "fleet"]], on="aircraft", how="left")
    f["seats"] = f.fleet.map(r.seats)
    f["crew_id"], f["duty_id"], crews = _crew_plan(f, tz, r)
    hubs = f.orig.value_counts().index[: r.hubs].to_list()
    # Reserve pool: a share of the daily duties that start at each hub, on call all day.
    starts = f.groupby("duty_id").first()
    per_hub = starts[starts.orig.isin(hubs)].groupby(["date", "orig"]).size().groupby("orig").mean()
    res = [(f"R{h}{k}", h) for h, n in per_hub.items() for k in range(int(np.ceil(n * r.reserve_share)))]
    reserves = pd.DataFrame(res, columns=["crew_id", "base"])
    reserves["available_from"] = int(f.sched_dep.min())
    pax = _passengers(f, set(hubs), r, np.random.default_rng(seed))
    return Network(f, ac, crews, reserves, pax, hubs, tz)
