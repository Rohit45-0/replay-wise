"""Prepare or execute an account-checked Replywise CloudFormation change set."""
import argparse
import hashlib
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["plan", "apply", "status"])
    p.add_argument("--profile", help="Named Replywise profile. Omit in a signed-in AWS CloudShell.")
    p.add_argument("--account", required=True)
    p.add_argument("--region", default="us-east-1")
    p.add_argument("--environment", choices=["staging", "production"], default="staging")
    p.add_argument("--alerts", help="Operator email for subscription to AWS alerts")
    p.add_argument("--model", default="amazon.nova-pro-v1:0")
    p.add_argument("--change-set")
    args = p.parse_args()
    if not (args.account.isdecimal() and len(args.account) == 12):
        p.error("Supply the expected 12-digit personal AWS account ID.")
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    actual = session.client("sts").get_caller_identity()["Account"]
    if actual != args.account:
        raise SystemExit("AWS account mismatch. No deployment actions taken.")
    cf = session.client("cloudformation")
    stack = "replywise-" + args.environment
    if args.action == "status":
        details = cf.describe_stacks(StackName=stack)["Stacks"][0]
        print(details["StackStatus"], details.get("Outputs", []))
        return
    if args.action == "apply":
        if not args.change_set:
            p.error("--change-set is required. Use the set returned by plan.")
        change = cf.describe_change_set(StackName=stack, ChangeSetName=args.change_set)
        if change["StackName"] != stack or change["Status"] != "CREATE_COMPLETE":
            raise SystemExit("The reviewed change set is unavailable.")
        cf.execute_change_set(StackName=stack, ChangeSetName=change["ChangeSetId"])
        # Stack state can transition while the client polls; handle either create or update here.
        while True:
            detail = cf.describe_stacks(StackName=stack)["Stacks"][0]
            state = detail["StackStatus"]
            print(state, flush=True)
            if state in {"CREATE_COMPLETE", "UPDATE_COMPLETE"}:
                print(detail.get("Outputs", []))
                return
            if state.endswith("FAILED") or "ROLLBACK" in state or state.startswith("DELETE"):
                raise SystemExit("CloudFormation did not complete. Inspect stack events.")
            time.sleep(15)
    if not args.alerts or "@" not in args.alerts:
        p.error("--alerts must be an operator email you control.")
    artifact = ROOT / "artifacts" / "replywise.zip"
    if not artifact.is_file():
        raise SystemExit("Build artifacts/replywise.zip with infra/build.py first.")
    bucket = f"replywise-release-{actual}-{args.region}"
    s3 = session.client("s3")
    try:
        s3.head_bucket(Bucket=bucket, ExpectedBucketOwner=actual)
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise
        extra = {} if args.region == "us-east-1" else {"CreateBucketConfiguration":{"LocationConstraint":args.region}}
        s3.create_bucket(Bucket=bucket, **extra)
    s3.put_public_access_block(Bucket=bucket, ExpectedBucketOwner=actual, PublicAccessBlockConfiguration={
        "BlockPublicAcls":True, "IgnorePublicAcls":True, "BlockPublicPolicy":True, "RestrictPublicBuckets":True})
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    key = f"releases/{digest}.zip"
    s3.upload_file(str(artifact), bucket, key, ExtraArgs={"ExpectedBucketOwner":actual, "ServerSideEncryption":"AES256"})
    try:
        stack_status = cf.describe_stacks(StackName=stack)["Stacks"][0]["StackStatus"]
        kind = "CREATE" if stack_status == "REVIEW_IN_PROGRESS" else "UPDATE"
    except ClientError as exc:
        if "does not exist" not in exc.response["Error"]["Message"]:
            raise
        kind = "CREATE"
    name = "release-" + digest[:12] + "-" + str(int(time.time()))
    params = {"Environment":args.environment, "ModelId":args.model, "ArtifactBucket":bucket,
              "ArtifactKey":key, "AlertEmail":args.alerts}
    result = cf.create_change_set(StackName=stack, ChangeSetName=name, ChangeSetType=kind,
        TemplateBody=(ROOT / "infra" / "template.yml").read_text(encoding="utf8"),
        Capabilities=["CAPABILITY_IAM"], Parameters=[{"ParameterKey":k,"ParameterValue":v} for k,v in params.items()])
    cf.get_waiter("change_set_create_complete").wait(ChangeSetName=result["Id"])
    change = cf.describe_change_set(ChangeSetName=result["Id"])
    for row in change["Changes"]:
        r = row["ResourceChange"]
        print(r["Action"],r["LogicalResourceId"],r.get("Replacement",""))
    print("Reviewed change-set name:",name)


if __name__ == "__main__":
    main()
