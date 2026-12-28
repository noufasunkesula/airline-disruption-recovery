# Cost model (ap-south-1, a few hours of live running)

| Component | Driver | Estimate |
|---|---|---|
| Lambda (arm64) | ~50 recovery hours × (aircraft MILP 3 GB ~10 s + crew 3 GB ~5 s + small steps) | < $0.15 |
| Step Functions | Standard: ~10 transitions per hour · Express what-if: a few dozen | < $0.01 |
| EventBridge bus + Scheduler | ~10 advisories per twin hour | free tier |
| DynamoDB on-demand | board writes (~2,500 items per hour published) | ~$0.10 |
| S3 + KMS | twin state (~30 MB pickle) per hour, ledger, 1 CMK prorated | ~$0.10 |
| SQS | review queue + DLQ | free tier |
| Bedrock Nova Lite | advisories ~400 tokens each, copilot ~3k tokens per question, guardrail units | ~$0.20 |
| CloudWatch | dashboard + 5 alarms + logs (3-day retention) | ~$0.15 |
| ECR | ~600 MB image | < $0.10 |
| **Total for a demo session** | | **≈ $1** |

No NAT gateways, load balancers or always-on compute. An idle platform costs ~$0 apart from the KMS key
(prorated $1/month), which is destroyed with the stack.
