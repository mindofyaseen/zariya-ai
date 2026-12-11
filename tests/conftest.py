import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# Offline, deterministic: local store, no models, no AWS.
os.environ.setdefault("ZARIYA_LOCAL_STORE", tempfile.mkdtemp(prefix="zariya-test-"))
os.environ.setdefault("ZARIYA_LOCAL_KEYS", "test-key=test-tenant")
os.environ["ZARIYA_MODELS_STRONG"] = ""
os.environ["ZARIYA_MODELS_FAST"] = ""
os.environ["ZARIYA_LLM_CACHE"] = "off"
os.environ["ZARIYA_STATE_MACHINE_ARN"] = ""
SAMPLES = ROOT / "sample_data" / "al_noor_traders"
