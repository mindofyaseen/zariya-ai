"""Dev helper: load tenant ERP credentials from Secrets Manager (never from files)."""
import json
import boto3

def creds(erp: str, tenant: str = "demo-karachi-traders") -> dict:
    sm = boto3.client("secretsmanager", region_name="us-east-1")
    return json.loads(sm.get_secret_value(SecretId=f"unseen/tenant/{tenant}/erp/{erp}")["SecretString"])
