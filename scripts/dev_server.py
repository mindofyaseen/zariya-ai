"""Local dev server: serves web/ and routes /api/* to the same Lambda handler used in AWS.
Uses a local folder store (no DynamoDB/S3) but the real ERPs (creds from Secrets Manager) and Bedrock.
  python scripts/dev_server.py  ->  http://localhost:8787  (access key: dev)"""
import json
import os
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("ZARIYA_LOCAL_STORE", str(ROOT / ".local-store"))
os.environ.setdefault("ZARIYA_LOCAL_KEYS", "dev=demo-karachi-traders")
os.environ.setdefault("ZARIYA_LLM_CACHE_DIR", str(ROOT / ".llm-cache"))
os.environ.setdefault("ZARIYA_OWN_BUSINESS", "Al-Noor Traders")
os.environ.setdefault("ZARIYA_MODELS_STRONG", "us.anthropic.claude-opus-4-6-v1,us.anthropic.claude-opus-4-5-20251101-v1:0,us.amazon.nova-pro-v1:0")
os.environ.setdefault("ZARIYA_MODELS_FAST", "us.amazon.nova-2-lite-v1:0,us.amazon.nova-pro-v1:0")
from zariya.service.api import handler  # noqa: E402


class H(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "web"), **kw)

    def _api(self, method):
        n = int(self.headers.get("content-length") or 0)
        ev = {"requestContext": {"http": {"method": method}}, "rawPath": self.path.split("?")[0], "headers": dict(self.headers),
              "body": self.rfile.read(n).decode() if n else ""}
        out = handler(ev)
        self.send_response(out["statusCode"])
        for k, v in out["headers"].items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(out["body"].encode())

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self._api("GET")
        if self.path.startswith("/config.js"):
            body = b'window.ZARIYA_CONFIG={"api":"","stage":"local"};'
            self.send_response(200); self.send_header("content-type", "text/javascript"); self.end_headers(); self.wfile.write(body)
            return
        return super().do_GET()

    def do_POST(self):
        return self._api("POST")

    def do_PUT(self):  # local stand-in for the S3 presigned PUT
        n = int(self.headers.get("content-length") or 0)
        key = self.path.split("/local-upload/", 1)[-1]
        p = Path(os.environ["ZARIYA_LOCAL_STORE"]) / key
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(self.rfile.read(n))
        self.send_response(200); self.end_headers()


if __name__ == "__main__":
    print("Zariya AI dev server on http://localhost:8787  (key: dev)")
    ThreadingHTTPServer(("127.0.0.1", 8787), H).serve_forever()
