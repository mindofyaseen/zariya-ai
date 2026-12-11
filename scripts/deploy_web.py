"""Deploy web/ to AWS Amplify Hosting (manual deployment, no Git connection).

    python scripts/deploy_web.py            # app id + branch from `terraform output`
Zips web/ with a config.js that points the client at the same origin (/api is proxied by Amplify),
uploads the zip to the presigned URL Amplify returns and waits for the deployment to finish."""
from __future__ import annotations

import io
import json
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[1]
TF = ROOT / "infra" / "terraform" / "envs" / "hackathon"


def tf_out(name: str) -> str:
    return subprocess.run(["terraform", "output", "-raw", name], cwd=TF, capture_output=True, text=True, check=True, shell=sys.platform == "win32").stdout.strip()


def build_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted((ROOT / "web").rglob("*")):
            if f.is_file() and f.name != "config.js" and "__pycache__" not in f.parts:
                z.write(f, f.relative_to(ROOT / "web").as_posix())
        z.writestr("config.js", 'window.ZARIYA_CONFIG={"api":"","stage":"aws-amplify"};')
    return buf.getvalue()


def main() -> None:
    app_id = sys.argv[1] if len(sys.argv) > 1 else tf_out("amplify_app_id")
    amp = boto3.client("amplify", region_name="us-east-1")
    dep = amp.create_deployment(appId=app_id, branchName="main")
    data = build_zip()
    req = urllib.request.Request(dep["zipUploadUrl"], data=data, method="PUT", headers={"content-type": "application/zip"})
    urllib.request.urlopen(req, timeout=120).read()
    amp.start_deployment(appId=app_id, branchName="main", jobId=dep["jobId"])
    job = {"status": "UNKNOWN"}
    for _ in range(60):
        try:
            job = amp.get_job(appId=app_id, branchName="main", jobId=dep["jobId"])["job"]["summary"]
        except Exception as e:  # network blips while polling must not abort a deployment that is running
            print("poll retry:", type(e).__name__, file=sys.stderr); time.sleep(5); continue
        if job["status"] in ("SUCCEED", "FAILED", "CANCELLED"):
            break
        time.sleep(5)
    print(json.dumps({"app": app_id, "job": dep["jobId"], "status": job["status"], "bytes": len(data)}))
    if job["status"] != "SUCCEED":
        sys.exit(1)


if __name__ == "__main__":
    main()
