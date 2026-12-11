"""Reset the demo ERPs to an empty, configured state (fictional company only), so a live demo starts clean.
Runs on the ERP host through SSM (no SSH), then re-runs bootstrap_erps.py to refresh credentials.
  python scripts/reset_demo.py [--odoo] [--erpnext]   (default: both)
(MariaDB root password is the frappe_docker pwd.yml default; MariaDB is only reachable inside the docker network.)
Admin passwords are read on the host from Secrets Manager; nothing secret is printed or passed in the command."""
import subprocess
import sys
import time

import boto3

REGION = "us-east-1"
ODOO = r"""
set -e
SECRET=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id unseen/platform/erp-bootstrap --query SecretString --output text)
ODOO_PW=$(echo "$SECRET" | jq -r .odoo_admin_password)
cd /opt/odoo
docker compose stop odoo
docker compose exec -T db dropdb -U odoo --if-exists --force unseen
docker compose run --rm odoo odoo -c /etc/odoo/odoo.conf -d unseen -i base,contacts,sale_management,purchase,stock,account --without-demo=all --stop-after-init >/dev/null 2>&1
echo "env['res.users'].browse(2).write({'password': '$ODOO_PW'}); env.cr.commit()" | docker compose run --rm -T odoo odoo shell -c /etc/odoo/odoo.conf -d unseen --no-http >/dev/null 2>&1
docker compose up -d odoo
echo ODOO_RESET_OK
"""
ERPNEXT = r"""
set -e
SECRET=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id unseen/platform/erp-bootstrap --query SecretString --output text)
PW=$(echo "$SECRET" | jq -r .erpnext_admin_password)
cd /opt/erpnext
C=$(docker compose ps -q backend)
docker exec "$C" bench --site frontend reinstall --yes --admin-password "$PW" --db-root-username root --db-root-password admin >/dev/null 2>&1
docker exec "$C" bench --site frontend install-app erpnext >/dev/null 2>&1 || true
docker compose restart backend websocket queue-short queue-long scheduler frontend >/dev/null 2>&1 || docker compose restart >/dev/null 2>&1
echo ERPNEXT_RESET_OK
"""


def run(script: str, iid: str) -> str:
    ssm = boto3.client("ssm", region_name=REGION)
    cid = ssm.send_command(InstanceIds=[iid], DocumentName="AWS-RunShellScript", TimeoutSeconds=1800,
                           Parameters={"commands": [script], "executionTimeout": ["1800"]})["Command"]["CommandId"]
    while True:
        time.sleep(10)
        r = ssm.get_command_invocation(CommandId=cid, InstanceId=iid)
        if r["Status"] not in ("Pending", "InProgress", "Delayed"):
            return r["Status"] + "\n" + r["StandardOutputContent"][-1500:] + r["StandardErrorContent"][-1500:]


def clear_tenant_state(tenant: str = "demo-karachi-traders") -> None:
    """ERP ids in the link map and the master list are only valid for the ERP databases we just wiped."""
    bucket = f"unseen-uploads-{boto3.client('sts').get_caller_identity()['Account']}"
    s3 = boto3.client("s3", region_name=REGION)
    for key in ("links/odoo.json", "links/erpnext.json", "master/dataset.json"):
        s3.delete_object(Bucket=bucket, Key=f"tenants/{tenant}/{key}")
    print("tenant link map + master cleared")


def main() -> None:
    which = [a.strip("-") for a in sys.argv[1:]] or ["odoo", "erpnext"]
    ec2 = boto3.client("ec2", region_name=REGION)
    iid = ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": ["unseen-erp-host"]}, {"Name": "instance-state-name", "Values": ["running"]}]
                                 )["Reservations"][0]["Instances"][0]["InstanceId"]
    for name in which:
        print(name, "->", run(ODOO if name == "odoo" else ERPNEXT, iid))
    clear_tenant_state()
    time.sleep(20)
    subprocess.run([sys.executable, __file__.replace("reset_demo.py", "bootstrap_erps.py"),
                    "https://odoo-18-206-33-15.sslip.io", "https://erpnext-18-206-33-15.sslip.io"], check=True)


if __name__ == "__main__":
    main()
