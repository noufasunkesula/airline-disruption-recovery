"""Seed the AWS digital twin: replay locally up to a start time, upload network + state + movements, set the clock.

    python -m scripts.seed_twin --start 2026-01-24T09:00Z --bucket p3-irops-data-<acct> --table p3-irops-ops --profile p1
"""
import argparse
import pickle

import boto3
import pandas as pd
from boto3.dynamodb.conditions import Key

from irops.data import EPOCH
from irops.recovery import Optimizer
from irops.replay import ROOT, run


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", default="2026-01-24T09:00Z")
    p.add_argument("--bucket", required=True)
    p.add_argument("--table", required=True)
    p.add_argument("--profile", default=None)
    p.add_argument("--region", default="ap-south-1")
    a = p.parse_args()
    now = int((pd.Timestamp(a.start) - EPOCH).total_seconds() // 60)
    net, st, _ = run(Optimizer(), until=now, verbose=True, finalize=False)
    sess = boto3.Session(profile_name=a.profile, region_name=a.region)
    s3, tbl = sess.client("s3"), sess.resource("dynamodb").Table(a.table)
    s3.put_object(Bucket=a.bucket, Key="twin/net.pkl", Body=pickle.dumps(net, protocol=pickle.HIGHEST_PROTOCOL))
    s3.put_object(Bucket=a.bucket, Key="twin/state.pkl", Body=pickle.dumps(st, protocol=pickle.HIGHEST_PROTOCOL))
    s3.put_object(Bucket=a.bucket, Key="twin/movements.parquet", Body=(ROOT / "data" / "movements.parquet").read_bytes())
    for pk in ("ADVISORY", "LEASE", "LEDGER", "KPI"):
        for it in tbl.query(KeyConditionExpression=Key("pk").eq(pk))["Items"]:
            tbl.delete_item(Key={"pk": it["pk"], "sk": it["sk"]})
    t = (now // 60) * 60
    tbl.put_item(Item={"pk": "CLOCK", "sk": "twin", "now": t, "iso": f"{EPOCH + pd.Timedelta(minutes=t):%Y-%m-%dT%H:%MZ}"})
    print("seeded twin at", a.start, "flights", st.n)


if __name__ == "__main__":
    main()
