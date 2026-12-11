#!/bin/bash
# One Odoo server now holds one database per business (unseen = Al-Noor, madina = Madina Electric).
# A first visit without ?db= and without a session would land on the (disabled) database selector:
# send it to Al-Noor's database, the original one. Links written by Zariya always carry ?db=.
set -euo pipefail
F=/opt/caddy/Caddyfile
grep -q "@odoo_nodb" $F && { echo "already set"; exit 0; }
HOST=$(grep -m1 -o "^odoo-[^ ]*" $F)
python3 - "$F" "$HOST" <<'PY'
import sys
f, host = sys.argv[1], sys.argv[2]
s = open(f).read()
old = host + " {\n  reverse_proxy 127.0.0.1:8069\n}"
assert old in s, "odoo block not found"
new = host + """ {
  @odoo_nodb {
    path /web /web/login /odoo /odoo/*
    not query db=*
    not header Cookie *session_id=*
  }
  redir @odoo_nodb {path}?db=unseen 302
  reverse_proxy 127.0.0.1:8069
}"""
open(f, "w").write(s.replace(old, new))
PY
docker exec caddy caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1 && docker exec caddy caddy reload --config /etc/caddy/Caddyfile
echo reloaded
