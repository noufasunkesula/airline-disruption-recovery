"""Evaluate the advisory parser (Nova via Bedrock) on advisories generated from the storm's measured capacity.

    python -m scripts.eval_advisory --profile p1 --models apac.amazon.nova-micro-v1:0 apac.amazon.nova-lite-v1:0
"""
import argparse
import json

import boto3
from botocore.config import Config

from irops import advisory, replay


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--profile", default=None)
    p.add_argument("--region", default="ap-south-1")
    p.add_argument("--models", nargs="+", default=["apac.amazon.nova-micro-v1:0", "apac.amazon.nova-lite-v1:0"])
    p.add_argument("-n", type=int, default=120)
    a = p.parse_args()
    _, st, cap, _ = replay.setup()
    advs = advisory.generate(cap, a.n)
    known = set(cap.airports)
    peak = {ap: int(cap.peak[i]) for i, ap in enumerate(cap.airports)}
    client = boto3.Session(profile_name=a.profile, region_name=a.region).client(
        "bedrock-runtime", config=Config(retries={"mode": "adaptive", "max_attempts": 12}))
    out = {}
    for m in a.models:
        r = advisory.evaluate(advs, client, m, known, peak)
        rows = r.pop("rows")
        out[m] = r
        (replay.ROOT / "results" / f"advisory_eval_{m.split('.')[-1].split(':')[0]}.jsonl").write_text(
            "\n".join(json.dumps(x) for x in rows))
        print(m, json.dumps(r))
    (replay.ROOT / "results" / "advisory_eval.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
