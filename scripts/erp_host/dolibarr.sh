#!/bin/bash
# Adds Dolibarr (open-source ERP) to the ERP host. Idempotent. Run over SSM:
#   python scripts/ssm_run.py scripts/erp_host/dolibarr.sh   (after replacing __DOLIBARR_HOST__)
# Passwords come from the Terraform-managed secret unseen/platform/erp-bootstrap; nothing is in git.
# Small memory limits keep cost flat: it shares the existing t3.xlarge with Odoo and ERPNext.
set -euo pipefail
HOST="__DOLIBARR_HOST__"
SECRET=$(aws secretsmanager get-secret-value --region us-east-1 --secret-id unseen/platform/erp-bootstrap --query SecretString --output text)
DPW=$(echo "$SECRET" | jq -r .dolibarr_admin_password)
DBPW=$(echo "$SECRET" | jq -r .dolibarr_db_password)
[ "$DPW" != "null" ] && [ "$DBPW" != "null" ] || { echo "dolibarr passwords missing in bootstrap secret (terraform apply first)"; exit 1; }

mkdir -p /opt/dolibarr && cd /opt/dolibarr
umask 077
cat > .env <<ENV
DOLI_DB_PASSWORD=$DBPW
DOLI_ADMIN_PASSWORD=$DPW
ENV
cat > compose.yml <<YML
services:
  db:
    image: mariadb:11
    environment:
      MARIADB_RANDOM_ROOT_PASSWORD: "1"
      MARIADB_DATABASE: dolidb
      MARIADB_USER: dolidbuser
      MARIADB_PASSWORD: \${DOLI_DB_PASSWORD}
    volumes: [dolibarr-db:/var/lib/mysql]
    mem_limit: 512m
    restart: unless-stopped
  web:
    image: dolibarr/dolibarr:latest
    depends_on: [db]
    environment:
      DOLI_DB_HOST: db
      DOLI_DB_NAME: dolidb
      DOLI_DB_USER: dolidbuser
      DOLI_DB_PASSWORD: \${DOLI_DB_PASSWORD}
      DOLI_URL_ROOT: "https://$HOST"
      DOLI_ADMIN_LOGIN: admin
      DOLI_ADMIN_PASSWORD: \${DOLI_ADMIN_PASSWORD}
      DOLI_COMPANY_NAME: "Bilal General Store (FICTIONAL SAMPLE)"
      DOLI_COMPANY_COUNTRYCODE: "PK"
      DOLI_ENABLE_MODULES: "Societe,Facture,Product,Stock,Banque,Fournisseur,Api"
      DOLI_INIT_DEMO: "0"
      PHP_INI_DATE_TIMEZONE: "Asia/Karachi"
    ports: ["127.0.0.1:8090:80"]
    volumes: [dolibarr-docs:/var/www/documents]
    mem_limit: 512m
    restart: unless-stopped
volumes: { dolibarr-db: {}, dolibarr-docs: {} }
YML
docker compose up -d

if ! grep -q "$HOST" /opt/caddy/Caddyfile; then
  umask 022
  printf '%s {\n  reverse_proxy 127.0.0.1:8090\n}\n' "$HOST" >> /opt/caddy/Caddyfile
  docker exec caddy caddy reload --config /etc/caddy/Caddyfile
fi
for i in $(seq 1 60); do
  code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8090/ || true)
  [ "$code" = "200" ] || [ "$code" = "302" ] && break
  sleep 5
done
echo "dolibarr http: $code"
docker compose ps --format '{{.Name}} {{.Status}}'
docker compose exec -T web sh -c 'grep -m1 "DOL_VERSION" /var/www/html/filefunc.inc.php || true'
