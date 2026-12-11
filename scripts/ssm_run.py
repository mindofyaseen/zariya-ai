"""Run a shell script on the ERP host through SSM Run Command (no SSH) and print its output.
Usage: python scripts/ssm_run.py <script.sh | -c "commands"> [--timeout 900]"""
from __future__ import annotations

import argparse
import sys
import time

import boto3

REGION = "us-east-1"


def instance_id() -> str:
    ec2 = boto3.client("ec2", region_name=REGION)
    r = ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": ["unseen-erp-host"]},
                                        {"Name": "instance-state-name", "Values": ["running"]}])
    return r["Reservations"][0]["Instances"][0]["InstanceId"]


def run(script: str, timeout: int = 900) -> tuple[str, str, str]:
    ssm = boto3.client("ssm", region_name=REGION)
    iid = instance_id()
    cid = ssm.send_command(InstanceIds=[iid], DocumentName="AWS-RunShellScript", TimeoutSeconds=timeout,
                           Parameters={"commands": [script], "executionTimeout": [str(timeout)]})["Command"]["CommandId"]
    t0 = time.time()
    while True:
        time.sleep(4)
        try:
            r = ssm.get_command_invocation(CommandId=cid, InstanceId=iid)
        except ssm.exceptions.InvocationDoesNotExist:
            continue
        if r["Status"] not in ("Pending", "InProgress", "Delayed"):
            return r["Status"], r["StandardOutputContent"], r["StandardErrorContent"]
        if time.time() - t0 > timeout + 60:
            return "Timeout", "", ""


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("script", nargs="?")
    ap.add_argument("-c", dest="cmd")
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()
    body = a.cmd if a.cmd else open(a.script, encoding="utf-8").read()
    status, out, err = run(body, a.timeout)
    print(status)
    print(out[-20000:])
    if err.strip():
        print("STDERR:", err[-5000:], file=sys.stderr)
    sys.exit(0 if status == "Success" else 1)
