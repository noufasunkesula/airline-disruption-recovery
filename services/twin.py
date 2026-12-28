"""The digital twin on AWS: network, live state and capacity in S3, plus advisory overlays from DynamoDB."""
from __future__ import annotations

import hashlib
import io
import json
import os
import pickle
import time

import boto3
import pandas as pd
from boto3.dynamodb.conditions import Key

from irops import capacity
from irops.data import EPOCH

BUCKET = os.environ.get("DATA_BUCKET", "")
TABLE = os.environ.get("STATE_TABLE", "")
NS = "IROPS"

s3 = boto3.client("s3")
ddb = boto3.resource("dynamodb")
cw = boto3.client("cloudwatch")
_cache: dict = {}


def get_obj(key: str) -> bytes:
    return s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()


def put_obj(key: str, body: bytes, ctype="application/octet-stream"):
    s3.put_object(Bucket=BUCKET, Key=key, Body=body, ContentType=ctype)


def load_pickle(key: str):
    return pickle.loads(get_obj(key))


def save_pickle(key: str, obj):
    put_obj(key, pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL))


def table():
    return ddb.Table(TABLE)


def network():
    if "net" not in _cache:
        _cache["net"] = load_pickle("twin/net.pkl")
    return _cache["net"]


def state():
    return load_pickle("twin/state.pkl")


def save_state(st):
    save_pickle("twin/state.pkl", st)


def base_capacity(st):
    if "cap" not in _cache:
        m = pd.read_parquet(io.BytesIO(get_obj("twin/movements.parquet")))
        h0, h1 = int(st.sched_dep.min() // 60) - 2, int(st.sched_dep.max() // 60) + 48
        base = (pd.Timestamp("2026-01-08") - pd.Timestamp("2026-01-01")).days * 24
        _cache["cap"] = capacity.Capacity(m, st.airports, h0, h1, (base, base + 14 * 24))
    return _cache["cap"]


class AdvisoryCapacity:
    """Planner view: validated advisories override the forecast; execution still uses the true capacity."""

    def __init__(self, base, advisories: list[dict], airports: list[str]):
        self.base, self.airports = base, airports
        idx = {a: i for i, a in enumerate(airports)}
        self.windows = [(idx[a["airport"]], int(a["start_hour"]), int(a["end_hour"]), int(a["rate_per_hour"]))
                        for a in advisories if a["airport"] in idx]

    def true(self, a, hour):
        return self.base.true(a, hour)

    def forecast(self, a, hour, now_min, exact_min):
        for ap, h0, h1, rate in self.windows:
            if ap == a and h0 <= hour < h1:
                return rate
        return self.base.forecast(a, hour, now_min, exact_min)


def advisories() -> list[dict]:
    items = table().query(KeyConditionExpression=Key("pk").eq("ADVISORY"))["Items"]
    return [{k: (int(v) if k in ("start_hour", "end_hour", "rate_per_hour") else v) for k, v in i.items()} for i in items]


def planner_capacity(st):
    return AdvisoryCapacity(base_capacity(st), advisories(), st.airports)


def clock() -> int:
    item = table().get_item(Key={"pk": "CLOCK", "sk": "twin"}).get("Item")
    return int(item["now"])


def set_clock(now: int):
    table().put_item(Item={"pk": "CLOCK", "sk": "twin", "now": now, "iso": iso(now)})


def acquire_lease(owner: str, ttl_s: int = 900) -> bool:
    """One recovery loop at a time: conditional write on a lease item."""
    now = int(time.time())
    try:
        table().put_item(
            Item={"pk": "LEASE", "sk": "loop", "owner": owner, "expires": now + ttl_s},
            ConditionExpression="attribute_not_exists(pk) OR expires < :now",
            ExpressionAttributeValues={":now": now})
        return True
    except ddb.meta.client.exceptions.ConditionalCheckFailedException:
        return False


def release_lease(owner: str):
    try:
        table().delete_item(Key={"pk": "LEASE", "sk": "loop"}, ConditionExpression="#o = :o",
                            ExpressionAttributeNames={"#o": "owner"}, ExpressionAttributeValues={":o": owner})
    except ddb.meta.client.exceptions.ConditionalCheckFailedException:
        pass


def iso(minutes: int) -> str:
    return f"{EPOCH + pd.Timedelta(minutes=int(minutes)):%Y-%m-%dT%H:%MZ}"


def ledger_append(entry: dict) -> str:
    """Hash-chained decision ledger: each entry commits to the previous head (tamper-evident)."""
    t = table()
    head = t.get_item(Key={"pk": "LEDGER", "sk": "head"}).get("Item", {})
    prev = head.get("hash", "0" * 64)
    seq = int(head.get("seq", 0)) + 1
    body = json.dumps(entry | {"seq": seq, "prev": prev}, sort_keys=True, default=str)
    h = hashlib.sha256(body.encode()).hexdigest()
    put_obj(f"ledger/{seq:06d}.json", json.dumps({"hash": h, "entry": json.loads(body)}).encode(), "application/json")
    t.put_item(Item={"pk": "LEDGER", "sk": "head", "hash": h, "seq": seq})
    return h


def metrics(values: dict[str, float]):
    cw.put_metric_data(Namespace=NS, MetricData=[{"MetricName": k, "Value": float(v)} for k, v in values.items()])
