# Connecting an ERP: how to share credentials safely

**Never paste credentials into chat, email, Git or the app.** Put them in AWS Secrets Manager. The worker reads them at run time, and only for the tenant they belong to.

Secret name: `unseen/tenant/<tenant_id>/erp/<erp>` (demo tenant: `demo-karachi-traders`)
Value: one JSON object with the fields below.

```bash
aws secretsmanager create-secret --region us-east-1 \
  --name unseen/tenant/demo-karachi-traders/erp/zoho_books \
  --secret-string file://zoho.json          # use put-secret-value if it already exists
rm zoho.json                                 # do not leave the file around
```

You can also use the AWS Console: Secrets Manager → Store a new secret → Other type → Plaintext, paste the JSON, and use the name above.

| `<erp>` | Required JSON fields | Where to get them |
|---|---|---|
| `zoho_books` | `client_id`, `client_secret`, `refresh_token`, `organization_id`, `dc` (e.g. `com`, `in`) | api-console.zoho.com → Self Client → generate a code with scope `ZohoBooks.fullaccess.all` → exchange it for a refresh token. The org id is in Books → Settings → Organization. |
| `quickbooks` | `client_id`, `client_secret`, `refresh_token`, `realm_id`, `sandbox` (`true`) | developer.intuit.com → app → Keys (Development) → OAuth Playground → refresh token + realm id. *The refresh token rotates; Zariya writes the new one back to the secret.* |
| `xero` | `client_id`, `client_secret`, `refresh_token`, `tenant_id` | developer.xero.com → app (Web, scopes `accounting.transactions accounting.contacts accounting.settings offline_access`) → authorise the **Demo Company** → refresh token; tenant id from `GET /connections`. Rotates; written back. |
| `salesforce` | `instance_url`, `client_id`, `client_secret` | Developer Edition org → External Client App / Connected App with **Client Credentials Flow** enabled and a run-as user. |
| `sap_b1` | `service_layer_url`, `company_db`, `username`, `password` | Your B1 partner sandbox (Service Layer, usually `https://host:50000/b1s/v1`). |
| `netsuite` | `account_id`, `consumer_key`, `consumer_secret`, `token_id`, `token_secret` | Setup → Integration (TBA enabled) → access token for a role with REST web services. |
| `dynamics_bc` | `tenant_id`, `client_id`, `client_secret`, `environment` (e.g. `sandbox`), `company_id` | Entra ID app registration with the `API.ReadWrite.All` app permission → register it in BC (*Microsoft Entra Applications*) → company id from `GET /companies`. |
| `sage` | `client_id`, `client_secret`, `refresh_token` | developer.sage.com → app → OAuth (authorization code) against a UK/IE/CA trial business. Rotates; written back. *Connector tier: not live-tested yet.* |
| `tally` | `url`, `company` | TallyPrime on a Windows PC with *Connectivity → TallyPrime acts as Server* (port 9000), exposed through a private tunnel URL; `company` = the open company's exact name. *Connector tier: not live-tested yet.* |
| `odoo` / `erpnext` | managed by `scripts/bootstrap_erps.py` | Already set up for the demo hosts. |
| `dolibarr` | `url`, `api_key` | Managed by `scripts/bootstrap_dolibarr.py` (demo business `demo-bilal-store`). The login API is enabled only for the moment the key is issued, then switched off again. |

**From the API (Scope v3):** an owner (or the platform admin acting in a business) can call `POST /api/erps/<erp>/connect` with `{"credentials": {...}}`. Zariya writes the secret under that business's own prefix, runs a health check, and never returns or logs the values. Unknown field names are dropped.

After the secret exists, select the ERP on the **Migrate** screen. The first run is a normal migration: plan → your approval → write. If authentication fails, the job shows the ERP's own error message, and the secret value is never shown.

Least privilege: give each ERP integration user only the permissions it needs (contacts, items, invoices/bills, payments, stock), never full admin.
