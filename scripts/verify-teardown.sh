#!/usr/bin/env bash
# Confirms nothing tagged project=p3-irops-recovery (or named p3-irops-*) is left running.
set -uo pipefail
P=${AWS_PROFILE:-p1}; R=${AWS_REGION:-ap-south-1}; EXPECT=986724427840
ACCT=$(aws sts get-caller-identity --profile "$P" --query Account --output text)
[ "$ACCT" = "$EXPECT" ] || { echo "wrong account $ACCT"; exit 2; }
left=0
chk() { local n="$1"; shift; local out; out=$("$@" --profile "$P" --region "$R" --output text 2>/dev/null | grep -v '^None$' | grep -v '^$'); if [ -n "$out" ]; then echo "LEFT  $n: $out"; left=1; else echo "clean $n"; fi; }
chk lambda       aws lambda list-functions --query "Functions[?starts_with(FunctionName,'p3-irops')].FunctionName"
chk stepfn       aws stepfunctions list-state-machines --query "stateMachines[?starts_with(name,'p3-irops')].name"
chk schedules    aws scheduler list-schedules --query "Schedules[?starts_with(Name,'p3-irops')].Name"
chk dynamodb     aws dynamodb list-tables --query "TableNames[?starts_with(@,'p3-irops')]"
chk s3           aws s3api list-buckets --query "Buckets[?starts_with(Name,'p3-irops')].Name"
chk ecr          aws ecr describe-repositories --query "repositories[?starts_with(repositoryName,'p3-irops')].repositoryName"
chk guardrails   aws bedrock list-guardrails --query "guardrails[?starts_with(name,'p3-irops')].name"
chk iam-roles    aws iam list-roles --query "Roles[?starts_with(RoleName,'p3-irops')].RoleName"
chk log-groups   aws logs describe-log-groups --query "logGroups[?contains(logGroupName,'p3-irops') ].logGroupName"
chk alarms       aws cloudwatch describe-alarms --query "MetricAlarms[?starts_with(AlarmName,'p3-irops')].AlarmName"
chk dashboards   aws cloudwatch list-dashboards --query "DashboardEntries[?starts_with(DashboardName,'p3-irops')].DashboardName"
chk event-bus    aws events list-event-buses --query "EventBuses[?starts_with(Name,'p3-irops')].Name"
chk sqs          aws sqs list-queues --queue-name-prefix p3-irops --query "QueueUrls"
chk http-api     aws apigatewayv2 get-apis --query "Items[?starts_with(Name,'p3-irops')].Name"
# KMS keys cannot be deleted at once: a key in PendingDeletion is gone for billing, so only live keys count.
kms_live() {
  for k in $(aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=p3-irops-recovery \
               --resource-type-filters kms --query "ResourceTagMappingList[].ResourceARN" "$@"); do
    st=$(aws kms describe-key --key-id "$k" --query "KeyMetadata.KeyState" "$@")
    [ "$st" = "PendingDeletion" ] || echo "$k ($st)"
  done
}
chk kms-live     kms_live
echo; [ $left = 0 ] && echo "TEARDOWN VERIFIED: nothing left" || { echo "RESOURCES REMAIN"; exit 1; }
