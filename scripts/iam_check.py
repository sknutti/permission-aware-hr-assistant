"""Least-privilege check of the two runtime roles on AWS, with the IAM policy simulator.

Read-only and free. Each case is (action, resource, context, expected): "allowed" cases are
what the role must do, "implicitDeny" cases are near misses it must never do. The simulator
reads the roles' identity policies; the key policy is checked by the deploy itself (the
smoke test's 200s need the Lambda, SSM and S3 Vectors paths through the key).

    uv run python scripts/iam_check.py "$(terraform -chdir=infra output -raw knowledge_base_id)" \
      "$(aws kms describe-key --key-id alias/pa-hr-data --query KeyMetadata.Arn --output text)"
"""

import json
import sys

import boto3

session = boto3.Session(profile_name="pa-rag", region_name="us-east-1")
iam = session.client("iam")
acct = session.client("sts").get_caller_identity()["Account"]
r = "us-east-1"
kb_id, key = sys.argv[1], sys.argv[2]
kb_arn = f"arn:aws:bedrock:{r}:{acct}:knowledge-base/{kb_id}"
haiku = "anthropic.claude-haiku-4-5-20251001-v1:0"
haiku_profile = f"arn:aws:bedrock:{r}:{acct}:inference-profile/us.{haiku}"
sonnet = f"arn:aws:bedrock:{r}::foundation-model/anthropic.claude-sonnet-4-6"
titan = f"arn:aws:bedrock:{r}::foundation-model/amazon.titan-embed-text-v2:0"
param = f"arn:aws:ssm:{r}:{acct}:parameter/pa-hr/openfga/preshared-key"
chunks = f"arn:aws:s3:::pa-hr-kb-chunks-{acct}"
index = f"arn:aws:s3vectors:{r}:{acct}:bucket/pa-hr-vectors-aws/index/chunks"
lambda_logs = f"arn:aws:logs:{r}:{acct}:log-group:/aws/lambda/pa-hr-api"


def via(service: str) -> list[dict[str, object]]:
    return [
        {
            "ContextKeyName": "kms:ViaService",
            "ContextKeyValues": [f"{service}.{r}.amazonaws.com"],
            "ContextKeyType": "string",
        }
    ]


own_account = [
    {
        "ContextKeyName": "aws:ResourceAccount",
        "ContextKeyValues": [acct],
        "ContextKeyType": "string",
    }
]

CASES = {
    "pa-hr-api": [
        ("bedrock:Retrieve", kb_arn, [], "allowed"),
        ("bedrock:InvokeModel", haiku_profile, [], "allowed"),
        ("ssm:GetParameter", param, [], "allowed"),
        ("kms:Decrypt", key, via("ssm"), "allowed"),
        ("kms:Decrypt", key, via("lambda"), "allowed"),
        ("logs:PutLogEvents", f"{lambda_logs}:log-stream:x", [], "allowed"),
        # near misses
        ("bedrock:InvokeModel", sonnet, [], "implicitDeny"),
        ("bedrock:InvokeModel", titan, [], "implicitDeny"),
        (
            "bedrock:Retrieve",
            f"arn:aws:bedrock:{r}:{acct}:knowledge-base/OTHERKB123",
            [],
            "implicitDeny",
        ),
        ("bedrock:RetrieveAndGenerate", kb_arn, [], "implicitDeny"),
        ("ssm:GetParameter", f"arn:aws:ssm:{r}:{acct}:parameter/other", [], "implicitDeny"),
        ("ssm:PutParameter", param, [], "implicitDeny"),
        ("kms:Decrypt", key, via("s3"), "implicitDeny"),
        ("kms:Encrypt", key, via("ssm"), "implicitDeny"),
        ("s3:GetObject", f"{chunks}/contextual/x", own_account, "implicitDeny"),
        ("s3vectors:QueryVectors", index, [], "implicitDeny"),
        (
            "logs:PutLogEvents",
            f"arn:aws:logs:{r}:{acct}:log-group:/aws/other:log-stream:x",
            [],
            "implicitDeny",
        ),
        ("iam:PassRole", f"arn:aws:iam::{acct}:role/pa-hr-kb", [], "implicitDeny"),
    ],
    "pa-hr-kb": [
        ("bedrock:InvokeModel", titan, [], "allowed"),
        ("s3:ListBucket", chunks, own_account, "allowed"),
        ("s3:GetObject", f"{chunks}/contextual/x", own_account, "allowed"),
        ("s3vectors:PutVectors", index, [], "allowed"),
        ("s3vectors:QueryVectors", index, [], "allowed"),
        ("kms:Decrypt", key, via("s3"), "allowed"),
        ("kms:Decrypt", key, via("s3vectors"), "allowed"),
        ("kms:GenerateDataKey", key, via("s3vectors"), "allowed"),
        # near misses
        ("bedrock:InvokeModel", haiku_profile, [], "implicitDeny"),
        ("s3:PutObject", f"{chunks}/contextual/x", own_account, "implicitDeny"),
        ("s3:DeleteObject", f"{chunks}/contextual/x", own_account, "implicitDeny"),
        ("s3vectors:DeleteIndex", index, [], "implicitDeny"),
        ("kms:Decrypt", key, via("ssm"), "implicitDeny"),
        ("kms:GenerateDataKey", key, via("s3"), "implicitDeny"),
        ("ssm:GetParameter", param, [], "implicitDeny"),
        ("bedrock:Retrieve", kb_arn, [], "implicitDeny"),
    ],
}

failures = 0
for role, cases in CASES.items():
    role_arn = iam.get_role(RoleName=role)["Role"]["Arn"]
    for action, resource, context, expected in cases:
        res = iam.simulate_principal_policy(
            PolicySourceArn=role_arn,
            ActionNames=[action],
            ResourceArns=[resource],
            ContextEntries=context,
        )["EvaluationResults"][0]
        got = res["EvalDecision"]
        ok = got == expected
        failures += not ok
        ctx = (
            f" via {context[0]['ContextKeyValues'][0].split('.')[0]}"
            if context and context[0]["ContextKeyName"] == "kms:ViaService"
            else ""
        )
        target = resource.rsplit(":", 1)[-1][-48:]
        mark = "ok  " if ok else "FAIL"
        print(f"{mark} {role:10} {action}{ctx} on {target}: expected {expected}, got {got}")
print(json.dumps({"cases": sum(map(len, CASES.values())), "failures": failures}))
sys.exit(1 if failures else 0)
