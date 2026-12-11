#!/bin/bash
# Adds one more Odoo database (one per business) on the running ERP host. Idempotent.
# Placeholder __DB__ is replaced by the caller (lowercase letters/digits only).
# The web login for that business is https://<odoo host>/web/login?db=__DB__
set -euo pipefail
DB="__DB__"
[[ "$DB" =~ ^[a-z][a-z0-9]{1,20}$ ]] || { echo "bad db name"; exit 1; }
cd /opt/odoo
SECRET=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id unseen/platform/erp-bootstrap --query SecretString --output text)
ODOO_PW=$(echo "$SECRET" | jq -r .odoo_admin_password)
EXISTS=$(docker compose exec -T db psql -U odoo -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='$DB'" || true)
if [ "$EXISTS" != "1" ]; then
  docker compose run --rm odoo odoo -c /etc/odoo/odoo.conf -d "$DB" -i base,contacts,sale_management,purchase,stock,account \
    --without-demo=all --stop-after-init >/dev/null 2>&1
  echo "env['res.users'].browse(2).write({'password': '$ODOO_PW'}); env.cr.commit()" | \
    docker compose run --rm -T odoo odoo shell -c /etc/odoo/odoo.conf -d "$DB" --no-http >/dev/null 2>&1
  echo "created $DB"
else
  echo "$DB exists"
fi
# allow every business database: unseen (Al-Noor) + one per added business
DBS=$(docker compose exec -T db psql -U odoo -d postgres -tAc "SELECT string_agg(datname, '|') FROM pg_database WHERE datname NOT IN ('postgres','template0','template1')")
sed -i "s/^dbfilter = .*/dbfilter = ^($DBS)\$/" odoo.conf
sed -i "/^db_name = /d" odoo.conf
grep dbfilter odoo.conf
docker compose restart odoo >/dev/null 2>&1
sleep 8
curl -s -o /dev/null -w "odoo http: %{http_code}\n" "http://127.0.0.1:8069/web/login?db=$DB"
