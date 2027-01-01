"""Costs, operating rules and model sizes in one place. Values are documented in docs/DECISIONS.md."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Rules:
    # Aircraft
    turn_min: dict = field(default_factory=lambda: {"narrow": 30, "wide": 60})  # min turn; 5th pct scheduled = 35
    seats: dict = field(default_factory=lambda: {"narrow": 172, "wide": 285})
    wide_if_distance_over: int = 3000                                              # tails flying > this are widebody
    load_factor: float = 0.85
    # Crew (simplified, inspired by 14 CFR Part 117 unaugmented two-pilot limits)
    report_before_dep: int = 60
    release_after_arr: int = 15
    min_crew_connect: int = 30          # crew changing aircraft
    min_rest: int = 600                 # 10 h
    max_block_day: int = 540            # 9 h flight time (8 h if report 20:00-04:59 local)
    max_block_night: int = 480
    reserve_share: float = 0.05         # reserve crews as a share of daily duties starting at a hub
    reserve_callout: int = 120          # minutes from call to report
    hubs: int = 8                       # top stations by departures hold reserves and maintenance
    # Crew accommodation (irops/hotel.py; modelled values, the sleep rule is 14 CFR 117.25)
    sleep_opportunity: int = 480        # 8 h uninterrupted sleep inside the rest period
    hotel_checkin: int = 15             # front desk + room
    transport_hub: int = 30             # normal one-way airport <-> contract hotel, hub
    transport_other: int = 20           # same, outstation
    storm_road_factor: float = 1.5      # transport x (1 + 1.5 x (1 - airport throughput ratio))
    road_memory_h: int = 6              # roads clear slower than runways: worst airport hour of the last 6 h
    overflow_transport_mult: float = 2.0
    walked_transport_mult: float = 3.0
    walked_wait: int = 60               # waiting at the airport while scheduling finds a room
    room_buffer: float = 0.15           # contract block = busiest normal night + 15 %
    min_rooms: int = 2
    # Passengers
    min_pax_connect: int = 40
    connect_share: float = 0.35         # share of pax on a hub-bound flight who connect onward
    rebook_window: int = 48 * 60        # beyond this a disrupted passenger is refunded / stranded
    # Recovery model
    delay_options: tuple = (0, 15, 30, 60, 90, 120, 180, 240, 360)
    horizon: int = 18 * 60              # look-ahead of each re-plan
    epoch: int = 60                     # re-plan every hour
    forecast_exact: int = 6 * 60        # capacity known exactly this far ahead; persistence beyond
    crew_feedback_rounds: int = 3       # aircraft <-> crew loop
    feedback_window: int = 4 * 60       # re-solve aircraft only for uncovered flights departing this soon
    # Legacy baseline
    legacy_cancel_after: int = 180      # cancel when projected delay exceeds this
    legacy_crew_desk_per_hour: int = 25 # manual crew re-assignments the desk can make per hour (system-wide)
    legacy_reset_hour_utc: int = 8      # overnight batch re-plan (~02:00-03:00 US Central)


@dataclass(frozen=True)
class Costs:
    # USD. Passenger time uses the US DOT value of travel time (~$50/h); cancellation adds rebooking/care/comp.
    pax_delay_per_min: float = 0.85
    flight_delay_per_min: float = 75.0      # crew, fuel, ground ops per aircraft-minute
    cancel_fixed: float = 4_000.0
    cancel_per_pax: float = 350.0
    swap: float = 300.0                     # aircraft swap vs. original tail
    out_of_position: float = 25_000.0       # aircraft short at a station at horizon end
    reserve_call: float = 1_500.0
    deadhead: float = 800.0
    uncovered_flight: float = 60_000.0      # a flight with no legal crew (must not fly)
    stranded_pax: float = 900.0


@dataclass(frozen=True)
class Config:
    rules: Rules = field(default_factory=Rules)
    costs: Costs = field(default_factory=Costs)


DEFAULT = Config()
