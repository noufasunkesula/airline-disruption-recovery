# Runbook

Prereqs: AWS CLI v2 (`aws login`, profile `p1`), Terraform ≥ 1.11, Python 3.13, draw.io desktop (diagrams only).

## 0 · Rebuild the data and replay the storm locally (no AWS)
```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt pytest matplotlib
pytest -q tests
IROPS_CARRIER=<two-letter BTS code> python -m irops.data      # downloads BTS months, writes anonymised Parquet
python -m irops.backtest --policy legacy                       # reactive recovery, ~10 min
python -m irops.backtest --policy optimizer                    # integrated recovery, ~25 min on a laptop
python -m irops.score                                          # results/summary.json
python -m scripts.eval_advisory --profile p1                     # Nova Micro vs Lite, needs Bedrock
python -m scripts.plot_results
```
The carrier code is an input, never a committed value. The anonymised Parquet in `data/` is enough to rerun
everything from `irops.backtest` onwards.

## 1 · Bootstrap (state bucket, ECR, OIDC role)
```bash
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap apply -var github_oidc_sub_prefix=<repo:owner@id/name@id>
```
Set repo variables `AWS_CI_ROLE_ARN` and `ECR_REPOSITORY_URL` from the outputs. A push to `main` builds,
scans and pushes `p3-irops-engine:<sha>`.

## 2 · Platform
```bash
terraform -chdir=infra/platform init
terraform -chdir=infra/platform apply -var image_uri=<ecr_url>:<sha>
python -m scripts.seed_twin --bucket <data_bucket> --table <ops_table> --profile p1   # twin at 24 Jan 09:00Z
```

## 3 · Operate
```bash
# one recovery hour (or enable the schedule: -var loop_enabled=true)
aws stepfunctions start-execution --state-machine-arn <recovery_state_machine_arn> --input '{}'
# ask the copilot through the Lambda (the HTTP API itself needs SigV4)
aws lambda invoke --function-name p3-irops-api --cli-binary-format raw-in-base64-out \
  --payload '{"routeKey":"POST /copilot","body":"{\"question\":\"Why was CA1754 cancelled?\"}"}' out.json && cat out.json
```
Kill switch: `-var loop_enabled=false`. The loop also halts itself when the guard rejects more than 10% of a
plan or any state fails. Advisories the validator rejects wait in the `p3-irops-advisory-review` queue.

## 4 · Teardown
```bash
terraform -chdir=infra/platform destroy -var image_uri=x
terraform -chdir=infra/bootstrap destroy
bash scripts/verify-teardown.sh     # must print TEARDOWN VERIFIED
```
