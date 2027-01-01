# Architecture decisions

## ADR-001 · A real storm, a real schedule, an anonymised carrier
The benchmark is the 22–30 January 2026 winter storm, replayed on the US DOT BTS on-time file of one large
network carrier ("Carrier A"): every flight with its tail number, scheduled times and real cancellations. The
carrier is never named. Its code is an input (`IROPS_CARRIER`), tails are hashed and flight numbers re-issued,
so the committed Parquet carries the operational structure, not the identity.

## ADR-002 · Airport capacity measured from the other airlines
A recovery benchmark that takes capacity from the carrier's own operations rewards it for its own
cancellations. Instead, each airport-hour's capacity is the operated/scheduled ratio of **all other airlines**
at that airport (3-hour window) × Carrier A's normal peak. That shows the real storm (DFW at 17% on the 25th)
and the real recovery gap: on the 27th the other airlines ran 79% at DFW and 99% at PHX, while Carrier A ran
31% and 55%.

## ADR-003 · Aircraft recovery as a time-space network MILP
Each flight gets copies at 0–360 min of delay (or is cancelled). Aircraft flow per fleet across
(airport, time) nodes from where each tail is now. Departures + arrivals respect slots per airport-hour, and
the end-of-horizon position is priced against the next wave. This is the standard airline-OR formulation:
exact, explainable, solved by HiGHS in ~5 s for ~2,000 flights over 18 h. A heuristic or RL policy would give
no optimality gap to report and no structure for an ops controller to audit.

## ADR-004 · Crew recovery in CP-SAT, coupled through feedback cuts
A monolithic aircraft+crew model is intractable inside an hourly loop. Crew is solved second, in OR-Tools
CP-SAT: keep crews on their own legs while legal, cut uncovered legs into duty-legal pieces, assign free
crews, deadheads and reserves. Pieces nobody can fly go back to the MILP as "not before T" or "cancel" cuts,
up to three rounds, only for near-term flights and only while the plan improves. Duty rules follow a
Part 117-style FDP table (report hour × legs), 9/8 h block and 10 h rest.

## ADR-005 · A deterministic plan guard after the optimisers
The solvers are trusted to optimise, not to be right. Six checks re-verify the final plan from scratch with
the executor's own rules: G1 aircraft continuity and turn, G2 crew legality, G3 slots, G4 no early departure,
G5 delay ≤ 6 h, G6 every flight crewed. A failing flight is held an hour, not cancelled. If more than 10% of a
plan fails, the state machine halts and the twin stops advancing.

## ADR-006 · Rolling horizon on a digital twin, the same for both policies
Every hour the planner sees the state and a capacity forecast (exact for 6 h, then persistence) and plans
18 h ahead. The executor then flies one hour against the **true** capacity. The reactive baseline (local
spare swaps, a crew desk capped at 25 reassignments/h, cancel past 3 h of delay, nightly reset) runs in the
same twin with the same crews, aircraft and rebooker, so the difference is the recovery policy. The twin is
optimistic compared with the real day (it has no de-icing queues, crew contact failures or ground staff
shortages), so both policies beat reality. The fair comparison is twin vs twin. A desk sensitivity run
(10 or 1,000 reassignments/h) moves the reactive disruption cost by at most 6%, and the reactive policy still trails the optimiser in every variant.

## ADR-007 · Passengers re-accommodated by one shared MILP
Disrupted passengers (cancelled leg or a connection under 40 min) are re-booked on direct or one-stop hub
paths within 48 h, under the real spare seats left on operated flights, in the order they were disrupted.
The same rebooker scores both policies, so passenger outcomes depend only on the flight plan.

## ADR-008 · The LLM extracts, code decides
ATC advisories arrive as free text. In the first evaluation the model was asked for ISO timestamps, and it
guessed the year and month wrongly in a large share of cases. The redesign has Nova return the raw `DDHHMM`
groups exactly as written. Code resolves them against the receipt time, and a validator checks the airport,
the receipt window (−6/+36 h), rate ≤ the airport's peak, and ground stop ⇒ rate 0. Results on 120 generated
advisories: Nova Lite got 102/106 valid ones exact, accepted **0** wrong values and blocked 14/14 malformed
ones. The 4 valid advisories it missed all carried a prompt injection that the model obeyed (rate 999); the
validator rejected them, so they went to human review. Nova Micro accepted 29 wrong values and let 2 malformed ones through, so the
platform uses Lite. A Bedrock Guardrail screens input first; rejected advisories go to an SQS review queue.

## ADR-009 · Serverless, one image, two roles
Ten Lambda handlers share one arm64 container image (NumPy, SciPy/HiGHS, OR-Tools). Step Functions Standard
runs the hourly loop with Catch → Halt on every task. Step Functions Express runs the what-if Map
synchronously for the copilot. EventBridge carries advisories and Scheduler drives the clock. State lives in
S3 (pickled twin, plans, hash-chained ledger) and one DynamoDB table (clock, lease, board, KPIs, advisories).
The loop role can write; the read role (API, copilot, what-if) cannot touch the live plan. Nothing runs when
idle: no NAT, no load balancer, no containers.

## ADR-010 · The copilot can explain, never act
Nova Lite answers controllers through four read-only tools (flight, KPIs, advisories, what-if). A Bedrock
Guardrail denies requests to bypass duty, rest, capacity or guard limits, plus prompt attacks. Answers must
quote tool results. The HTTP API uses IAM (SigV4) auth.

## ADR-011 · Concurrency and audit
One loop at a time, enforced by a conditional-write lease in DynamoDB. Every published plan is appended to
a SHA-256 hash chain in S3 (KMS), with the head in DynamoDB, so any later edit to a past plan breaks the
chain.

## ADR-012 · Keyless delivery
GitHub Actions assumes an IAM role through OIDC, scoped to this repository's `main` branch and to pushing one
ECR repository. Gates: ruff, pytest, terraform fmt/validate/tflint, Checkov, Trivy (config + image) and
gitleaks. Terraform state sits in S3 with native lockfiles. The provider pins the account ID.

## ADR-013 · Crew rest counts from hotel to hotel
A flat 10 h release-to-report rest is legal on paper but can fail at the hotel desk: under 14 CFR 117.25 the
rest must hold an 8 h uninterrupted sleep opportunity, so shuttle and check-in time come out of it. In a
snowstorm, with the contract hotel full, 10 h is not enough. `irops/hotel.py` models it:

- **Rooms:** each station's contract block is sized to its busiest pre-storm night of away-from-base rests,
  plus 15 %. Beyond that, an overflow hotel (same size, twice as far), then "walked" (a 1 h wait and three
  times as far). Crews check in first come, first served, and the tier fixes their rest.
- **Transport:** 30 min one way at hubs, 20 min elsewhere, scaled by `1 + 1.5 × (1 − throughput ratio)`, so
  a closed airport has 2.5× slower roads. The ratio is the same exogenous signal the aircraft model uses.
- **Rest:** `max(10 h, 8 h sleep + 15 min check-in + transport both ways [+ wait])`. At home base: 10 h.
- **Reserves:** call-out notice grows by the extra drive time in bad weather.

The replay world always applies these rules. The optimiser can plan hotel-blind (the flat rule) or
hotel-aware; the guard checks with the same rules the planner used. A flight whose published crew passes the
flat rule but fails hotel-to-hotel at departure is logged as a *hotel desk failure*.

Room counts and transport times are modelled, not measured: there is no public data on airline hotel
contracts. When the planner prices a crew's rest before it reaches the desk, it counts the crews already
checked in plus the crews at or flying into that station who release first (`CrewBook.occ_at_release`). A late
inbound is therefore planned into the overflow room it will really get, not the contract room earlier crews
have filled. Found by the full-hotel + late-inbound stress test (`irops/stress.py`). The same test showed the
road factor bouncing back to normal just after midnight, when the storm's delayed flights land and the
airport's hourly throughput ratio reaches 1.0 while the roads are still snowed in. Transport now uses the
worst ratio of the last 6 h (`road_memory_h`, `hotel.road_ratio`). The solvers stop at a time limit, so the
stress test repeats each replay (`--runs 3`) and reports ranges. Known simplifications:
rooms for flights not yet departed are not counted; line-crew bases are taken as the station of each crew's
first duty.
