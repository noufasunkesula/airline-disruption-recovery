"""Unit tests on a small synthetic network: rules, solvers, guard and parser safety. No data download needed."""
import numpy as np
import pandas as pd
import pytest

from irops import advisory, aircraft, crew, guard
from irops.data import infer_tz_offsets
from irops.network import build, duty_legal, fdp_limit
from irops.recovery import Optimizer
from irops.replay import execute
from irops.state import CANCELLED, DEPARTED, State

TZ = {"ATL": -300, "AAA": -300, "BBB": -300, "CCC": -360}


def _schedule(days=1):
    """Two tails shuttling ATL<->AAA and ATL<->BBB, one CCC round trip; 1 h blocks."""
    rows = []
    for day in range(days):
        d0 = (24 + day) * 1440 + 11 * 60            # 06:00 Eastern
        for k in range(4):
            t = d0 + k * 150
            o1, d1 = ("ATL", "AAA") if k % 2 == 0 else ("AAA", "ATL")
            o2, d2 = ("ATL", "BBB") if k % 2 == 0 else ("BBB", "ATL")
            rows += [("T1", o1, d1, t), ("T2", o2, d2, t + 20)]
        rows += [("T3", "ATL", "CCC", d0 + 60), ("T3", "CCC", "ATL", d0 + 200)]
    s = pd.DataFrame(rows, columns=["aircraft", "orig", "dest", "sched_dep"])
    s["block"] = 60
    s["sched_arr"] = s.sched_dep + 60
    s["date"] = (pd.Timestamp("2026-01-01") + pd.to_timedelta(s.sched_dep // 1440, unit="D")).dt.strftime("%Y-%m-%d")
    s["distance"] = 500
    s["flight_id"] = range(len(s))
    for c in ("cancelled", "diverted"):
        s[c] = 0
    s["cancel_code"], s["flight_no"], s["dep_delay"], s["arr_delay"] = "", "CA1", 0.0, 0.0
    return s.sort_values("sched_dep").reset_index(drop=True)


class Cap:
    """Capacity stub: `limit[(airport, hour)]` else unconstrained."""

    def __init__(self, limit=None):
        self.limit = limit or {}

    def true(self, a, h):
        return self.limit.get((a, h), 99)

    def forecast(self, a, h, now, exact):
        return self.true(a, h)


@pytest.fixture
def net():
    s = _schedule()
    return build(s, TZ, s.date.min(), s.date.max())


def test_fdp_table_and_duty_rules():
    assert fdp_limit(8 * 60, 2) == 14 * 60 and fdp_limit(2 * 60, 1) == 9 * 60 and fdp_limit(18 * 60, 6) == 9 * 60
    t = 10 * 60
    assert duty_legal(t, [(t + 60, t + 180)], 0)
    assert not duty_legal(t, [(t + 60, t + 60 + 600)], 0)            # 10 h block > 9 h limit


def test_tz_inference_recovers_offsets():
    df = pd.DataFrame({"Origin": ["ATL", "ORD", "ATL"], "Dest": ["ORD", "LAX", "LAX"],
                       "CRSDepTime": [800, 1000, 900], "CRSArrTime": [900, 1200, 1100], "CRSElapsedTime": [120, 240, 300]})
    off = infer_tz_offsets(df)
    assert off["ATL"] == -300 and off["ORD"] == -360 and off["LAX"] == -480


def test_network_crews_are_legal_on_the_published_schedule(net):
    f = net.flights
    for _, g in f.groupby("duty_id"):
        legs = list(zip(g.sched_dep, g.sched_arr, strict=True))
        assert duty_legal(int(g.sched_dep.iloc[0]) - 60, legs, TZ[g.orig.iloc[0]])
        assert (g.orig.iloc[1:].values == g.dest.iloc[:-1].values).all()


def test_crew_book_blocks_illegal_duty(net):
    st = State(net)
    b = st.crews.copy()
    c = 0
    o = int(b.loc[c])
    t = int(b.ready[c]) + 100
    assert b.check(c, o, t, t + 60)[0]
    assert b.check(c, (o + 1) % len(st.airports), t, t + 60)[1] == "position"
    b.fly(c, o, o, t, t + 600)                                      # long leg uses the block budget
    assert not b.check(c, o, t + 700, t + 760)[0]
    assert st.crews.report[c] == -1                                 # copy did not touch the live book


def test_unconstrained_day_flies_everything(net):
    st = State(net)
    cap = Cap()
    pol = Optimizer(ac_time_limit=10, crew_time_limit=5)
    t = (int(st.sched_dep.min()) // 60) * 60
    while (st.status == 0).any() and t < st.sched_dep.max() + 600:
        pol.plan(st, cap, t)
        execute(st, cap, t, t + 60)
        t += 60
    assert (st.status == DEPARTED).all()
    assert sum(r["violations"] for r in pol.log) == 0


def test_closed_airport_forces_cancellations_not_violations(net):
    st = State(net)
    ap = st.ap["AAA"]
    t0 = (int(st.sched_dep.min()) // 60) * 60
    cap = Cap({(ap, h): 0 for h in range(t0 // 60, t0 // 60 + 48)})   # AAA closed all day
    pol = Optimizer(ac_time_limit=10, crew_time_limit=5)
    t = t0
    while (st.status == 0).any() and t < st.sched_dep.max() + 600:
        pol.plan(st, cap, t)
        execute(st, cap, t, t + 60)
        t += 60
    to_aaa = (st.orig == ap) | (st.dest == ap)
    assert (st.status[to_aaa] == CANCELLED).all()
    assert (st.status[~to_aaa] == DEPARTED).all()                  # the rest of the network keeps flying
    assert sum(r["violations"] for r in pol.log) == 0


def test_capacity_is_respected_by_aircraft_milp(net):
    st = State(net)
    atl = st.ap["ATL"]
    t0 = (int(st.sched_dep.min()) // 60) * 60
    cap = Cap({(atl, h): 1 for h in range(t0 // 60, t0 // 60 + 48)})
    plan = aircraft.solve(st, cap, t0, time_limit=10)
    per_hour = {}
    for f, d in plan.dep.items():
        for a, h in ((st.orig[f], d // 60), (st.dest[f], (d + st.block[f]) // 60)):
            if a == atl:
                per_hour[h] = per_hour.get(h, 0) + 1
    assert max(per_hour.values()) <= 1


def test_guard_rejects_crewless_and_early_flights(net):
    st = State(net)
    t0 = (int(st.sched_dep.min()) // 60) * 60
    plan = aircraft.solve(st, Cap(), t0, time_limit=10)
    cp = crew.solve(st, plan.dep, plan.ac, t0)
    f = next(iter(plan.dep))
    dep = dict(plan.dep)
    dep[f] = int(st.sched_dep[f]) - 30
    crew_of = dict(cp.crew_of)
    g = [x for x in plan.dep if x != f][0]
    crew_of.pop(g)
    bad = guard.check(st, Cap(), t0, dep, plan.ac, crew_of, {})
    assert bad[f].startswith("G4") and bad[g].startswith("G6")


def test_advisory_validator_blocks_injection_and_bad_windows():
    known, peak = {"DFW"}, {"DFW": 79}
    ok = {"airport": "DFW", "program": "GROUND_DELAY_PROGRAM", "start_ddhhmm": "251500", "end_ddhhmm": "251800",
          "rate_per_hour": 20}
    rec = "2026-01-25T13:40Z"
    assert advisory.validate(ok, known, peak, rec) == []
    assert "rate above airport peak" in advisory.validate(ok | {"rate_per_hour": 999}, known, peak, rec)
    assert "window not positive" in advisory.validate(ok | {"end_ddhhmm": "251400"}, known, peak, rec)
    assert "unknown airport" in advisory.validate(ok | {"airport": "XQZ"}, known, peak, rec)
    assert any("receipt" in e for e in advisory.validate(ok, known, peak, "2026-01-27T13:40Z"))  # stale
    assert "ground stop with non-zero rate" in advisory.validate(ok | {"program": "GROUND_STOP"}, known, peak, rec)


def test_advisory_resolve_handles_month_rollover():
    r = advisory.resolve({"start_ddhhmm": "010200", "end_ddhhmm": "010400"}, "2026-01-31T23:00Z")
    assert r["start_utc"] == "2026-02-01T02:00Z"


def test_execution_never_departs_without_aircraft(net):
    st = State(net)
    t0 = (int(st.sched_dep.min()) // 60) * 60
    f = int(np.argmin(st.sched_dep))
    st.ac_loc[st.plan_ac[f]] = (st.orig[f] + 1) % len(st.airports)   # move the tail away
    execute(st, Cap(), t0, t0 + 120)
    assert st.status[f] != DEPARTED


def test_copilot_strips_model_reasoning():
    import re
    with open("services/handlers.py", encoding="utf-8") as fh:
        src = fh.read()
    pat = re.search(r're\.sub\(r"(.+?)", "", text, flags=re\.DOTALL\)', src).group(1)
    out = re.sub(pat, "", "<thinking>plan the tools</thinking> CA1754 was cancelled.", flags=re.DOTALL).strip()
    assert out == "CA1754 was cancelled."
