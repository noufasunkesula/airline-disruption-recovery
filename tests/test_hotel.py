"""Crew accommodation: rest counted hotel to hotel, room tiers, storm transport, blind vs aware planning."""
import numpy as np
import pytest

from irops.config import DEFAULT
from irops.hotel import HotelDesk, road_ratio
from irops.network import build
from irops.state import State
from tests.test_engine import TZ, Cap, _schedule

R = DEFAULT.rules


def _desk(n, rooms=2, transport=20, ratio=1.0):
    return HotelDesk(np.full(n, rooms), np.full(n, transport), lambda s, h: ratio, R)


def test_normal_weather_rest_stays_ten_hours():
    d = _desk(3)
    need, tier = d.rest_needed(0, 0, occupied=0)
    assert tier == 0 and need == R.min_rest                       # 8 h + 15 min + 2 x 20 min fits in 10 h


def test_storm_and_full_hotel_stretch_the_rest():
    d = _desk(3, transport=30, ratio=0.0)                           # airport shut: roads x2.5
    contract, _ = d.rest_needed(0, 0, occupied=0)
    overflow, t1 = d.rest_needed(0, 0, occupied=2)
    walked, t2 = d.rest_needed(0, 0, occupied=4)
    assert (t1, t2) == (1, 2)
    assert contract == 480 + 15 + 2 * 75                            # 75 min each way in the snow
    assert R.min_rest < contract < overflow < walked
    assert walked == 60 + 480 + 15 + 2 * 225


def test_roads_stay_snowed_in_when_the_airport_catches_up():
    row = np.array([0.0, 0.05, 0.1, 0.1, 0.2, 0.3, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0])
    assert road_ratio(row, 6, R.road_memory_h) == 0.0              # backlog lands at midnight: roads still shut
    assert road_ratio(row, 12, R.road_memory_h) == 1.0             # six clear hours later the roads are clear
    assert road_ratio(row, 99, R.road_memory_h) == 1.0             # past the end: clamped to the last hour
    assert road_ratio(row, -5, R.road_memory_h) == 0.0


@pytest.fixture
def world():
    s = _schedule()
    net = build(s, TZ, s.date.min(), s.date.max())
    st = State(net)
    st.crews.attach_hotel(_desk(len(st.airports), rooms=1, transport=30, ratio=0.0))
    return st


def _released_away(st, c, t):
    """Fly crew c away from base and release it at t."""
    b = st.crews
    o = int(b.loc[c])
    d = next(i for i in range(len(st.airports)) if i != o)
    b.ready[c] = 0
    b.fly(c, o, d, t - 60, t - 15)
    return d


def test_blind_plan_is_legal_on_paper_but_not_after_hotel_time(world):
    st = world
    b = st.crews
    rel = 2000
    d = _released_away(st, 0, rel)
    b.check_in(rel + 300)
    assert b.in_hotel[0] and b.occ[d] == 1 and b.rest_need[0] > R.min_rest
    dep = rel + R.min_rest + R.report_before_dep + 5                # report just after 10 h
    assert b.check_flat(0, d, dep, dep + 60)[0]                     # the flat rule says go
    assert b.check(0, d, dep, dep + 60) == (False, "rest")          # hotel to hotel says not yet
    later = rel + int(b.rest_need[0]) + R.report_before_dep
    assert b.check(0, d, later, later + 60)[0]


def test_second_crew_gets_the_overflow_hotel_and_check_out_frees_the_room(world):
    st = world
    b = st.crews
    d0 = _released_away(st, 0, 2000)
    b.loc[1] = b.loc[0] if b.base[1] != b.loc[0] else b.loc[1]
    b.report[1], b.release[1] = 1900, 2010
    if b.loc[1] == b.base[1]:
        pytest.skip("synthetic crews share a base")
    b.check_in(2400)
    assert b.hotel_tier[0] == 0 and b.hotel_tier[1] == 1 and b.occ[d0] == 2
    t = 2000 + int(b.rest_need[0]) + R.report_before_dep
    b.fly(0, d0, int(b.base[0]), t, t + 60)
    assert not b.in_hotel[0] and b.occ[d0] == 1


def test_planner_copy_switches_rule_without_touching_live_book(world):
    st = world
    b = st.crews
    rel = 2000
    d = _released_away(st, 0, rel)
    b.check_in(rel + 300)
    dep = rel + R.min_rest + R.report_before_dep + 5
    assert b.copy(aware=False).check(0, d, dep, dep + 60)[0]
    assert not b.copy().check(0, d, dep, dep + 60)[0]
    assert b.aware and b.occ[d] == 1


def test_whole_day_replays_with_hotels(world):
    from irops.recovery import Optimizer
    from irops.replay import execute
    st, cap = world, Cap()
    pol = Optimizer(ac_time_limit=10, crew_time_limit=5, hotel_aware=True)
    t = (int(st.sched_dep.min()) // 60) * 60
    while (st.status == 0).any() and t < st.sched_dep.max() + 600:
        pol.plan(st, cap, t)
        execute(st, cap, t, t + 60)
        st.crews.check_in(t + 60)
        t += 60
    assert (st.status == 1).all()
    assert not st.hotel_desk_fails


def test_late_inbound_is_planned_into_the_room_left_after_earlier_crews(world):
    st = world
    b = st.crews
    d = _released_away(st, 0, 2000)                                  # crew 0 lands first, room not yet taken
    late = next((c for c in range(1, len(b.loc)) if b.base[c] != d), None)
    if late is None:
        pytest.skip("synthetic crews all based at the destination")
    b.loc[late], b.report[late], b.release[late] = d, 1900, 2120     # late inbound into the same station
    assert b.occ[d] == 0 and b.occ_at_release(late) == 1             # crew 0 takes the only contract room
    projected = b._rest_req(late)
    b.project_rooms = False
    assert b._rest_req(late) < projected                             # old estimate: contract hotel
    b.project_rooms = True
    b.check_in(2120 + 300)
    assert b.hotel_tier[late] == 1 and b.rest_need[late] == projected
