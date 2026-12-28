"""Lambda handlers. One ARM64 image; Terraform picks the handler per function (image_config.command).

Recovery loop (Step Functions, one execution = one operating hour of the twin):
    tick -> solve_aircraft -> solve_crew -> [again? -> solve_aircraft] -> commit (plan guard) -> publish | halt
Event side:
    feed      publishes the next hours' ATC advisories onto the ops event bus (the "world")
    advisory  Guardrail -> Nova extraction -> deterministic validation -> capacity override or human review
Read side:
    api       HTTP API (IAM auth): KPIs, flight lookup, station board, and the ops copilot (Nova + tools)
    whatif    one scenario of the what-if fan-out (Step Functions Map)
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
import uuid

import boto3
import numpy as np

from irops import advisory as adv
from irops import aircraft, crew, recovery
from irops.replay import execute
from irops.state import CANCELLED, DEPARTED, SCHEDULED

from . import twin

MODEL = os.environ.get("COPILOT_MODEL", "apac.amazon.nova-lite-v1:0")
GUARDRAIL_ID = os.environ.get("GUARDRAIL_ID", "")
GUARDRAIL_VERSION = os.environ.get("GUARDRAIL_VERSION", "DRAFT")
BUS = os.environ.get("EVENT_BUS", "")
REVIEW_QUEUE = os.environ.get("REVIEW_QUEUE_URL", "")
WHATIF_SFN = os.environ.get("WHATIF_SFN_ARN", "")
GUARD_HALT_SHARE = float(os.environ.get("GUARD_HALT_SHARE", "0.10"))

_bedrock = boto3.client("bedrock-runtime")
_events = boto3.client("events")
_sqs = boto3.client("sqs")
_sfn = boto3.client("stepfunctions")


# ----------------------------------------------------------------------------- recovery loop
def tick(event, _ctx):
    run = event.get("run") or uuid.uuid4().hex[:12]
    if not twin.acquire_lease(run):
        return {"skip": True, "reason": "another recovery loop holds the lease"}
    now = twin.clock()
    return {"skip": False, "run": run, "now": now, "iso": twin.iso(now), "round": 1, "cuts_key": None,
            "prev_uncovered": None}


def solve_aircraft(event, _ctx):
    st = twin.state()
    cap = twin.planner_capacity(st)
    cuts = twin.load_pickle(event["cuts_key"]) if event.get("cuts_key") else {}
    ap = aircraft.solve(st, cap, event["now"], cuts, time_limit=60)
    key = f"runs/{event['run']}/aircraft-{event['round']}.pkl"
    twin.save_pickle(key, ap)
    return event | {"ap_key": key, "aircraft": {"flights": len(ap.flights), "flown": len(ap.dep),
                                                "cancel_planned": len(ap.cancelled), "shortfall": ap.shortfall,
                                                "status": ap.status, "seconds": round(ap.seconds, 2), "vars": ap.n_vars}}


def solve_crew(event, _ctx):
    st = twin.state()
    ap = twin.load_pickle(event["ap_key"])
    cp = crew.solve(st, ap.dep, ap.ac, event["now"])
    key = f"runs/{event['run']}/crew-{event['round']}.pkl"
    twin.save_pickle(key, cp)
    again = recovery.needs_another_round(st, ap, cp, event["now"], event.get("prev_uncovered"), event["round"])
    out = event | {"cp_key": key, "again": again,
                   "crew": {"kept": cp.kept, "repaired": cp.repaired, "reserves": cp.reserves,
                            "deadheads": cp.deadheaded, "uncovered": len(cp.uncovered), "status": cp.status,
                            "seconds": round(cp.seconds, 2)}}
    if again:
        cuts = twin.load_pickle(event["cuts_key"]) if event.get("cuts_key") else {}
        ck = f"runs/{event['run']}/cuts-{event['round']}.pkl"
        twin.save_pickle(ck, recovery.merge_cuts(cuts, cp.cuts))
        out |= {"cuts_key": ck, "round": event["round"] + 1, "prev_uncovered": len(cp.uncovered)}
    return out


def commit(event, _ctx):
    """Plan guard + commit into a candidate state. Too many violations = systemic fault: halt, do not advance."""
    st = twin.state()
    cap = twin.planner_capacity(st)
    ap, cp = twin.load_pickle(event["ap_key"]), twin.load_pickle(event["cp_key"])
    cuts = twin.load_pickle(event["cuts_key"]) if event.get("cuts_key") else {}
    rec = recovery.commit(st, cap, event["now"], ap, cp, cuts)
    ok = rec["violations"] <= max(3, GUARD_HALT_SHARE * max(rec["flown"], 1))
    key = f"runs/{event['run']}/committed.pkl"
    if ok:
        twin.save_pickle(key, st)
    detail = rec.pop("violation_detail")
    return event | {"guard_ok": ok, "committed_key": key if ok else None, "plan": rec,
                    "violations_sample": {str(k): v for k, v in list(detail.items())[:5]}}


def publish(event, _ctx):
    """Publish the approved plan (board, ledger, metrics, event), then advance the twin by one hour."""
    st = twin.load_pickle(event["committed_key"])
    now = event["now"]
    _write_board(st, now)
    plan_digest = hashlib.sha256(json.dumps(
        sorted((int(f), int(st.plan_dep[f]), int(st.plan_ac[f]), int(st.plan_crew[f]))
               for f in np.where((st.status == SCHEDULED) & (st.plan_dep < now + st.r.horizon))[0])).encode()).hexdigest()
    head = twin.ledger_append({"now": twin.iso(now), "plan_digest": plan_digest, "plan": event["plan"],
                               "aircraft": event["aircraft"], "crew": event["crew"], "rounds": event["round"]})
    cap = twin.base_capacity(st)
    ex = execute(st, cap, now, now + st.r.epoch)
    twin.save_state(st)
    twin.set_clock(now + st.r.epoch)
    done = st.sched_dep < now + st.r.epoch
    kpi = {"Cancelled": int((st.status == CANCELLED).sum()), "Departed": int((st.status == DEPARTED).sum()),
           "CancelRateToDate": float((st.status[done] == CANCELLED).mean()) if done.any() else 0.0,
           "UncoveredFlights": event["crew"]["uncovered"], "GuardViolations": event["plan"]["violations"],
           "SolveSecondsAircraft": event["aircraft"]["seconds"], "SolveSecondsCrew": event["crew"]["seconds"],
           "AircraftShortfall": event["aircraft"]["shortfall"], "ReserveCalls": int(st.crews.reserve_calls),
           "FlightsFlownThisHour": ex["flown"], "GuardApproved": 1}
    twin.metrics(kpi)
    twin.table().put_item(Item={"pk": "KPI", "sk": "latest", "now": twin.iso(now), "ledger_head": head,
                                **{k: str(v) for k, v in kpi.items()}})
    _emit("PlanPublished", {"now": twin.iso(now), "ledger_head": head, **kpi})
    twin.release_lease(event["run"])
    return {"now": twin.iso(now), "next": twin.iso(now + st.r.epoch), "ledger_head": head, "kpi": kpi}


def halt(event, _ctx):
    twin.metrics({"GuardApproved": 0, "GuardViolations": event.get("plan", {}).get("violations", 0)})
    _emit("RecoveryHalted", {"now": event.get("iso"), "reason": "plan guard rejected the plan",
                             "sample": event.get("violations_sample", {})})
    if event.get("run"):
        twin.release_lease(event["run"])
    return {"halted": True, "now": event.get("iso"), "sample": event.get("violations_sample", {})}


def _write_board(st, now: int):
    """Flights departing in the next 6 h, or decided this hour, go to DynamoDB for the API and copilot."""
    t = twin.table()
    sel = np.where(((st.status == SCHEDULED) & (st.plan_dep < now + 360))
                   | ((st.status == CANCELLED) & (st.cancel_time >= now - 60)))[0]
    with t.batch_writer() as bw:
        for f in sel:
            f = int(f)
            bw.put_item(Item={
                "pk": f"FLIGHT#{st.flight_no[f]}", "sk": str(st.date[f]), "flight_id": f,
                "route": f"{st.airports[st.orig[f]]}-{st.airports[st.dest[f]]}",
                "status": "CANCELLED" if st.status[f] == CANCELLED else "SCHEDULED",
                "sched_dep": twin.iso(st.sched_dep[f]), "plan_dep": twin.iso(st.plan_dep[f]),
                "delay_min": int(st.plan_dep[f] - st.sched_dep[f]) if st.status[f] == SCHEDULED else 0,
                "aircraft": st.ac_names[st.plan_ac[f]], "planned_aircraft": st.ac_names[st.orig_ac[f]],
                "crew": st.crew_names[st.plan_crew[f]] if st.plan_crew[f] >= 0 else "unassigned",
                "pax": int(st.pax[f]), "reason": st.reason.get(f, ""), "updated": twin.iso(now)})
    board = [{"flight": str(st.flight_no[f]), "route": f"{st.airports[st.orig[f]]}-{st.airports[st.dest[f]]}",
              "status": "CANCELLED" if st.status[f] == CANCELLED else "SCHEDULED",
              "sched_dep": twin.iso(st.sched_dep[f]), "plan_dep": twin.iso(st.plan_dep[f])} for f in sel]
    twin.put_obj("board/latest.json", json.dumps({"now": twin.iso(now), "flights": board}).encode(), "application/json")


def _emit(detail_type: str, detail: dict):
    if BUS:
        _events.put_events(Entries=[{"EventBusName": BUS, "Source": "irops.recovery", "DetailType": detail_type,
                                     "Detail": json.dumps(detail, default=str)}])


# ----------------------------------------------------------------------------- advisories
def feed(event, _ctx):
    """The world simulator: every 3 twin-hours, advisories for airports the storm is constraining."""
    st = twin.state()
    cap = twin.base_capacity(st)
    now = twin.clock()
    hour = now // 60
    if hour % 3 and not event.get("force"):
        return {"sent": 0}
    h = hour - cap.hour0
    rng = random.Random(hour)
    sent = []
    for a in range(len(cap.airports)):
        if 0 <= h < cap.ratio.shape[1] and cap.ratio[a, h] < 0.6 and cap.peak[a] >= 10:
            a_obj = adv.compose(cap, a, h, rng, dur=3)
            sent.append({"EventBusName": BUS, "Source": "irops.atc", "DetailType": "AtcAdvisory",
                         "Detail": json.dumps({"text": a_obj.text, "received_utc": a_obj.received_utc})})
    for i in range(0, len(sent), 10):
        _events.put_events(Entries=sent[i:i + 10])
    return {"sent": len(sent), "now": twin.iso(now)}


def advisory(event, _ctx):
    d = event.get("detail", event)
    text, received = d["text"], d["received_utc"]
    sha = hashlib.sha256(text.encode()).hexdigest()[:16]
    if GUARDRAIL_ID:
        g = _bedrock.apply_guardrail(guardrailIdentifier=GUARDRAIL_ID, guardrailVersion=GUARDRAIL_VERSION,
                                     source="INPUT", content=[{"text": {"text": text}}])
        if g["action"] == "GUARDRAIL_INTERVENED":
            return _review(text, received, sha, ["guardrail: prompt attack"], None)
    obj, usage = adv.parse_llm(text, _bedrock, MODEL)
    st = twin.state()
    cap = twin.base_capacity(st)
    peak = {ap: int(cap.peak[i]) for i, ap in enumerate(cap.airports)}
    errs = adv.validate(obj, set(cap.airports), peak, received) if obj else ["unparseable"]
    if errs:
        return _review(text, received, sha, errs, obj)
    r = adv.resolve(obj, received)
    import pandas as pd

    from irops.data import EPOCH
    h0 = int((pd.Timestamp(r["start_utc"]) - EPOCH).total_seconds() // 3600)
    h1 = int((pd.Timestamp(r["end_utc"]) - EPOCH).total_seconds() // 3600)
    twin.table().put_item(Item={"pk": "ADVISORY", "sk": f"{r['airport']}#{r['start_utc']}", "airport": r["airport"],
                                "program": r["program"], "start_hour": h0, "end_hour": h1,
                                "rate_per_hour": int(r["rate_per_hour"]), "start_utc": r["start_utc"],
                                "end_utc": r["end_utc"], "sha": sha, "text": text[:400]})
    twin.metrics({"AdvisoriesApplied": 1, "AdvisoryTokensIn": usage.get("inputTokens", 0)})
    return {"applied": True, "advisory": r}


def _review(text, received, sha, errs, obj):
    if REVIEW_QUEUE:
        _sqs.send_message(QueueUrl=REVIEW_QUEUE, MessageBody=json.dumps(
            {"text": text, "received_utc": received, "sha": sha, "errors": errs, "parsed": obj}))
    twin.metrics({"AdvisoriesToReview": 1})
    return {"applied": False, "errors": errs}


# ----------------------------------------------------------------------------- what-if
def whatif(event, _ctx):
    """One scenario: scale an airport's slots and/or add reserves, re-plan from the live state, report KPIs."""
    st = twin.state()
    base = twin.planner_capacity(st)
    now = twin.clock()
    sc = event.get("scenario", event)
    idx = st.ap.get(sc.get("airport", ""), -1)
    scale = float(sc.get("capacity_scale", 1.0))

    class Scaled:
        def true(self, a, h):
            return base.true(a, h)

        def forecast(self, a, h, n, e):
            v = base.forecast(a, h, n, e)
            return int(v * scale) if a == idx else v

    t0 = time.perf_counter()
    ap = aircraft.solve(st, Scaled(), now, {}, time_limit=45)
    cp = crew.solve(st, ap.dep, ap.ac, now)
    pax_cancel = int(sum(st.pax[f] for f in ap.cancelled))
    return {"name": sc.get("name", "scenario"), "airport": sc.get("airport"), "capacity_scale": scale,
            "cancel_planned": len(ap.cancelled), "pax_on_cancelled": pax_cancel, "uncovered": len(cp.uncovered),
            "shortfall": ap.shortfall, "objective_usd": round(float(ap.objective), 0),
            "seconds": round(time.perf_counter() - t0, 1)}


# ----------------------------------------------------------------------------- API + copilot
TOOLS = [
    {"toolSpec": {"name": "get_kpis", "description": "Latest network KPIs of the recovery (cancellations, uncovered "
                  "flights, guard status, ledger head).", "inputSchema": {"json": {"type": "object", "properties": {}}}}},
    {"toolSpec": {"name": "get_flight", "description": "Status, plan, aircraft, crew and the recorded reason for one "
                  "flight number (e.g. CA1234).", "inputSchema": {"json": {"type": "object", "properties": {
                      "flight_no": {"type": "string"}}, "required": ["flight_no"]}}}},
    {"toolSpec": {"name": "list_advisories", "description": "Validated ATC advisories currently applied to the planner. "
                  "Pass airport (3-letter IATA code) only if the user named one; otherwise omit it to list all.",
                  "inputSchema": {"json": {"type": "object", "properties": {"airport": {"type": "string"}}}}}},
    {"toolSpec": {"name": "run_whatif", "description": "Re-plan from the live state under scenarios, e.g. an airport "
                  "at a fraction of its forecast slots. Returns cancellations and cost per scenario.",
                  "inputSchema": {"json": {"type": "object", "properties": {
                      "airport": {"type": "string"},
                      "capacity_scales": {"type": "array", "items": {"type": "number"}}}, "required": ["airport"]}}}},
]

COPILOT_SYSTEM = (
    "You are the operations copilot of an airline's integrated operations control centre during irregular operations. "
    "Answer ONLY from tool results; quote flight numbers, times (UTC) and numbers exactly. If a tool has no data, "
    "say so. You cannot change the plan: decisions are made by the optimiser and approved by the plan guard; "
    "you explain them and run what-if scenarios. Keep answers under 120 words."
)


def _tool(name: str, args: dict) -> dict:
    t = twin.table()
    if name == "get_kpis":
        k = dict(t.get_item(Key={"pk": "KPI", "sk": "latest"}).get("Item", {}))
        if "CancelRateToDate" in k:      # the model reads a bare fraction as a percentage; hand it the percentage
            k["CancelRateToDatePct"] = round(float(k.pop("CancelRateToDate")) * 100, 2)
        return k
    if name == "get_flight":
        from boto3.dynamodb.conditions import Key
        items = t.query(KeyConditionExpression=Key("pk").eq(f"FLIGHT#{args['flight_no'].upper()}"),
                        ScanIndexForward=False, Limit=2)["Items"]
        return {"flights": items} if items else {"error": "flight not on the current board"}
    if name == "list_advisories":
        every = twin.advisories()
        ap = (args.get("airport") or "").upper()
        a = [x for x in every if not ap or x["airport"] == ap]
        if ap and not a:
            return {"advisories": [], "note": f"no validated advisory for {ap}", "all_active": every[-10:]}
        return {"advisories": a[-10:]}
    if name == "run_whatif":
        scales = args.get("capacity_scales") or [0.5, 1.0, 1.5]
        items = [{"name": f"{args['airport']} x{s}", "airport": args["airport"].upper(), "capacity_scale": s}
                 for s in scales[:4]]
        r = _sfn.start_sync_execution(stateMachineArn=WHATIF_SFN, input=json.dumps({"scenarios": items}))
        return json.loads(r.get("output", "{}")) if r["status"] == "SUCCEEDED" else {"error": r.get("error", r["status"])}
    return {"error": f"unknown tool {name}"}


def clean_answer(text: str) -> str:
    """Nova can emit its reasoning in <thinking> tags; controllers get only the answer."""
    return re.sub(r"<thinking>.*?</thinking>", "", text, flags=re.DOTALL).strip()


def copilot(question: str) -> dict:
    msgs = [{"role": "user", "content": [{"text": question}]}]
    trace = []
    for _ in range(5):
        kw = {"modelId": MODEL, "system": [{"text": COPILOT_SYSTEM}], "messages": msgs,
              "toolConfig": {"tools": TOOLS}, "inferenceConfig": {"maxTokens": 500, "temperature": 0}}
        if GUARDRAIL_ID:
            kw["guardrailConfig"] = {"guardrailIdentifier": GUARDRAIL_ID, "guardrailVersion": GUARDRAIL_VERSION}
        r = _bedrock.converse(**kw)
        msg = r["output"]["message"]
        msgs.append(msg)
        uses = [c["toolUse"] for c in msg["content"] if "toolUse" in c]
        if r["stopReason"] != "tool_use" or not uses:
            text = " ".join(c["text"] for c in msg["content"] if "text" in c)
            return {"answer": clean_answer(text), "tools": trace, "stop": r["stopReason"]}
        results = []
        for u in uses:
            out = _tool(u["name"], u.get("input", {}))
            trace.append({"tool": u["name"], "input": u.get("input", {})})
            results.append({"toolResult": {"toolUseId": u["toolUseId"],
                                           "content": [{"json": json.loads(json.dumps(out, default=str))}]}})
        msgs.append({"role": "user", "content": results})
    return {"answer": "I could not complete that within the tool budget.", "tools": trace}


def api(event, _ctx):
    route = event.get("routeKey", "")
    params = event.get("pathParameters") or {}
    try:
        if route == "GET /kpis":
            body = _tool("get_kpis", {})
        elif route == "GET /flights/{flight_no}":
            body = _tool("get_flight", {"flight_no": params["flight_no"]})
        elif route == "GET /board":
            body = json.loads(twin.get_obj("board/latest.json"))
        elif route == "POST /copilot":
            q = json.loads(event.get("body") or "{}").get("question", "")[:1000]
            body = copilot(q) if q else {"error": "question required"}
        else:
            return {"statusCode": 404, "body": json.dumps({"error": "not found"})}
        return {"statusCode": 200, "headers": {"content-type": "application/json"}, "body": json.dumps(body, default=str)}
    except Exception as e:  # noqa: BLE001 - surface a clean error to the caller, details in logs
        print("api error", repr(e))
        return {"statusCode": 500, "body": json.dumps({"error": "internal error"})}
