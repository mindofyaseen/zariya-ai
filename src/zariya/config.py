"""Runtime configuration. Model IDs are discovered per region and stored in env/config,
never hardcoded in business logic (see scripts/discover_models.py)."""
from __future__ import annotations

import os

REGION = os.environ.get("AWS_REGION", "us-east-1")
TABLE = os.environ.get("ZARIYA_TABLE", "unseen")
BUCKET = os.environ.get("ZARIYA_BUCKET", "")
SECRET_PREFIX = os.environ.get("ZARIYA_SECRET_PREFIX", "unseen/tenant")
# Comma separated, first available wins. Strong = extraction / agents / vision; fast = classification.
MODELS_STRONG = [m for m in os.environ.get("ZARIYA_MODELS_STRONG", "").split(",") if m]
MODELS_FAST = [m for m in os.environ.get("ZARIYA_MODELS_FAST", "").split(",") if m]
GUARDRAIL_USER_ID = os.environ.get("ZARIYA_GUARDRAIL_USER_ID", "")
GUARDRAIL_USER_VERSION = os.environ.get("ZARIYA_GUARDRAIL_USER_VERSION", "DRAFT")
GUARDRAIL_DATA_ID = os.environ.get("ZARIYA_GUARDRAIL_DATA_ID", "")
GUARDRAIL_DATA_VERSION = os.environ.get("ZARIYA_GUARDRAIL_DATA_VERSION", "DRAFT")
# off | read | write | readwrite : cached-responses mode for slow networks / demo fallback
LLM_CACHE = os.environ.get("ZARIYA_LLM_CACHE", "readwrite")
LLM_CACHE_DIR = os.environ.get("ZARIYA_LLM_CACHE_DIR", "")  # local dir; else S3 bucket prefix llm-cache/
STATE_MACHINE_ARN = os.environ.get("ZARIYA_STATE_MACHINE_ARN", "")
DEMO_KEYS_SECRET = os.environ.get("ZARIYA_DEMO_KEYS_SECRET", "unseen/platform/demo-keys")  # {"keys": {"<key>": "<tenant>"}}
WORKER_FUNCTION = os.environ.get("ZARIYA_WORKER_FUNCTION", "")
ERP_WRITE_THREADS = int(os.environ.get("ZARIYA_ERP_WRITE_THREADS", "4"))  # parallel ERP writes per ERP
DEFAULT_ERPS = [e for e in os.environ.get("ZARIYA_DEFAULT_ERPS", "odoo,erpnext").split(",") if e]
# The tenant's own business name(s), comma separated: tells a parchi WE issued (sale) from a bill we received (purchase).
OWN_BUSINESS_NAMES = [n.strip() for n in os.environ.get("ZARIYA_OWN_BUSINESS", "").split(",") if n.strip()]

DEMO_TENANT = os.environ.get("ZARIYA_DEMO_TENANT", "demo-karachi-traders")  # judges' "Demo shuru karein" session
DEMO_SESSION_SECONDS = int(os.environ.get("ZARIYA_DEMO_SESSION_SECONDS", "7200"))
DEMO_SESSIONS_PER_IP_HOUR = int(os.environ.get("ZARIYA_DEMO_SESSIONS_PER_IP_HOUR", "20"))
DEMO_SESSIONS_PER_HOUR = int(os.environ.get("ZARIYA_DEMO_SESSIONS_PER_HOUR", "300"))
