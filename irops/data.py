"""Real US flight data (BTS On-Time Reporting) -> an anonymised, UTC-normalised schedule.

The BTS file is public and keyless: one zip per month with every domestic flight of every reporting carrier,
including tail number, scheduled times (local), actual delays and cancellations.

We keep two things:
  * the schedule of ONE carrier (anonymised as "Carrier A": tails hashed, flights renumbered), and
  * hourly movement counts of ALL carriers per airport, used to measure how much throughput each airport
    really had during the storm (see capacity.py).

Local clock times are converted to UTC minutes with time-zone offsets inferred from the schedule itself
(arr_local - dep_local - block = tz(dest) - tz(orig)), so no external airport database is needed.
"""
from __future__ import annotations

import hashlib
import os
import zipfile
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd
import requests

BTS_URL = "https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_{y}_{m}.zip"
COLS = ["FlightDate", "Reporting_Airline", "Tail_Number", "Flight_Number_Reporting_Airline", "Origin", "Dest",
        "CRSDepTime", "CRSArrTime", "CRSElapsedTime", "DepDelay", "ArrDelay", "Cancelled", "CancellationCode",
        "Diverted", "Distance"]
REFERENCE_AIRPORT, REFERENCE_OFFSET = "ATL", -300  # Eastern Standard Time, minutes from UTC (January)
EPOCH = pd.Timestamp("2026-01-01", tz="UTC")       # all times are minutes since this instant


def download_month(year: int, month: int, raw_dir: Path) -> Path:
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = raw_dir / f"bts_{year}_{month}.zip"
    if not path.exists():
        r = requests.get(BTS_URL.format(y=year, m=month), timeout=600)
        r.raise_for_status()
        path.write_bytes(r.content)
    return path


def read_month(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if n.endswith(".csv"))
        return pd.read_csv(z.open(name), usecols=COLS, low_memory=False)


def _hhmm_to_min(x: pd.Series) -> pd.Series:
    x = x.astype(int) % 2400
    return (x // 100) * 60 + x % 100


def infer_tz_offsets(df: pd.DataFrame) -> dict[str, int]:
    """Solve tz(dest) - tz(orig) from scheduled local times, anchored at a reference airport."""
    d = df.dropna(subset=["CRSElapsedTime"])
    delta = (_hhmm_to_min(d.CRSArrTime) - _hhmm_to_min(d.CRSDepTime) - d.CRSElapsedTime.astype(int)) % 1440
    delta = ((delta + 720) % 1440) - 720
    delta = (np.round(delta / 60) * 60).astype(int)
    pairs = pd.DataFrame({"o": d.Origin.values, "d": d.Dest.values, "delta": delta.values})
    edge = pairs.groupby(["o", "d"]).delta.agg(lambda s: int(s.mode().iloc[0]))
    adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for (o, de), v in edge.items():
        adj[o].append((de, v))
        adj[de].append((o, -v))
    off = {REFERENCE_AIRPORT: REFERENCE_OFFSET}
    q = deque([REFERENCE_AIRPORT])
    while q:
        a = q.popleft()
        for b, v in adj[a]:
            if b not in off:
                off[b] = off[a] + v
                q.append(b)
    return off


def to_utc(df: pd.DataFrame, tz: dict[str, int]) -> pd.DataFrame:
    """Add sched_dep / sched_arr in UTC minutes since EPOCH, plus actual times where operated."""
    day = (pd.to_datetime(df.FlightDate).dt.tz_localize("UTC") - EPOCH).dt.days * 1440
    off = df.Origin.map(tz)
    out = df.assign(
        sched_dep=(day + _hhmm_to_min(df.CRSDepTime) - off).astype("Int64"),
        block=df.CRSElapsedTime.astype("Int64"),
    )
    out["sched_arr"] = out.sched_dep + out.block
    out["act_dep"] = out.sched_dep + out.DepDelay.round().astype("Int64")
    out["act_arr"] = out.sched_arr + out.ArrDelay.round().astype("Int64")
    return out


def _anon(s: str, salt: str) -> str:
    return "N" + hashlib.sha256((salt + s).encode()).hexdigest()[:5].upper()


def build(start: str, end: str, carrier: str, months: list[tuple[int, int]], raw_dir: Path,
          out_dir: Path, baseline: tuple[str, str]) -> dict[str, Path]:
    """Write schedule.parquet (Carrier A) and movements.parquet (all carriers, hourly) for [start, end]."""
    df = pd.concat([read_month(download_month(y, m, raw_dir)) for y, m in months], ignore_index=True)
    df = df[df.CRSElapsedTime.notna() & (df.CRSElapsedTime > 0)]
    tz = infer_tz_offsets(df)
    df = df[df.Origin.isin(tz) & df.Dest.isin(tz)]
    window = df.FlightDate.between(start, end) | df.FlightDate.between(*baseline)
    df = to_utc(df[window].copy(), tz)

    # Hourly movements per airport, scheduled vs. actually operated, split into Carrier A and everyone else.
    # The "other carriers" series is the exogenous throughput signal: it measures what the weather allowed
    # without rewarding Carrier A for its own cancellations.
    df["who"] = np.where(df.Reporting_Airline == carrier, "a", "other")
    ops = df[df.Cancelled == 0]
    mv = pd.concat([
        pd.DataFrame({"airport": df.Origin, "hour": df.sched_dep // 60, "kind": "sched_" + df.who}),
        pd.DataFrame({"airport": df.Dest, "hour": df.sched_arr // 60, "kind": "sched_" + df.who}),
        pd.DataFrame({"airport": ops.Origin, "hour": ops.act_dep // 60, "kind": "actual_" + ops.who}),
        pd.DataFrame({"airport": ops.Dest, "hour": ops.act_arr // 60, "kind": "actual_" + ops.who}),
    ])
    movements = mv.groupby(["airport", "hour", "kind"]).size().unstack(fill_value=0).reset_index()
    movements.columns.name = None

    salt = os.environ.get("IROPS_SALT", "carrier-a")
    a = df[(df.Reporting_Airline == carrier) & df.Tail_Number.notna()].copy()
    a = a.sort_values(["sched_dep"]).reset_index(drop=True)
    sched = pd.DataFrame({
        "flight_id": np.arange(len(a)),
        "flight_no": "CA" + (1000 + a.Flight_Number_Reporting_Airline.rank(method="dense").astype(int)).astype(str),
        "date": a.FlightDate.values,
        "aircraft": [_anon(t, salt) for t in a.Tail_Number],
        "orig": a.Origin.values, "dest": a.Dest.values,
        "sched_dep": a.sched_dep.astype(int).values, "sched_arr": a.sched_arr.astype(int).values,
        "block": a.block.astype(int).values, "distance": a.Distance.astype(int).values,
        "cancelled": a.Cancelled.astype(int).values, "cancel_code": a.CancellationCode.fillna("").values,
        "diverted": a.Diverted.astype(int).values,
        "dep_delay": a.DepDelay.values, "arr_delay": a.ArrDelay.values,
    })
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {"schedule": out_dir / "schedule.parquet", "movements": out_dir / "movements.parquet",
             "tz": out_dir / "tz.parquet"}
    sched.to_parquet(paths["schedule"], index=False)
    movements.to_parquet(paths["movements"], index=False)
    pd.DataFrame({"airport": list(tz), "utc_offset_min": list(tz.values())}).to_parquet(paths["tz"], index=False)
    return paths


def load(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
    s = pd.read_parquet(data_dir / "schedule.parquet")
    m = pd.read_parquet(data_dir / "movements.parquet")
    tz = pd.read_parquet(data_dir / "tz.parquet")
    return s, m, dict(zip(tz.airport, tz.utc_offset_min, strict=True))


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--carrier", default=os.environ.get("IROPS_CARRIER"), required=os.environ.get("IROPS_CARRIER") is None,
                   help="BTS reporting-carrier code to replay (kept out of the repo; output is anonymised)")
    p.add_argument("--start", default="2026-01-22")
    p.add_argument("--end", default="2026-01-30")
    p.add_argument("--baseline-start", default="2026-01-08")
    p.add_argument("--baseline-end", default="2026-01-21")
    a = p.parse_args()
    root = Path(__file__).resolve().parents[1] / "data"
    print(build(a.start, a.end, a.carrier, [(2026, 1)], root / "raw", root, (a.baseline_start, a.baseline_end)))
