"""Case study: 3 fictional businesses on one platform, each with its own ERP data.
  Al-Noor Traders (Karachi distributor)   -> Odoo db "unseen" + ERPNext   (demo key)
  Bilal Malik General Store (retailer)    -> Dolibarr                     (owner key)
  Madina Electric Store (Lahore)          -> Odoo db "madina"             (owner key)
Migrates Madina's files (plan -> approve -> write) and issues owner keys for Bilal and Madina.
Prints the new keys ONCE (they are stored hashed).  python scripts/setup_case_study.py <app_url> [--keys]"""
import sys

from setup_network_demo import call, migrate, tf_out

M = "demo-madina-electric"


def main(base: str) -> None:
    key = tf_out("admin_key")
    s, me = call(base, key, "GET", "/api/me", tenant=M)
    print("madina profile", s, me.get("business"), me.get("erps"))
    s, t = call(base, key, "POST", "/api/erps/odoo/test", {}, M)
    print("madina odoo", s, t.get("health"))
    s, jobs = call(base, key, "GET", "/api/jobs", tenant=M)
    if not any(j["status"] == "done" for j in jobs.get("jobs", [])):
        print("migrating Madina's files into its own Odoo database")
        migrate(base, key, M, "madina", ["odoo"])
    if "--keys" in sys.argv:
        for t in ("demo-bilal-store", M):
            s, k = call(base, key, "POST", f"/api/admin/tenants/{t}/keys", {"role": "owner", "label": "case study owner key"})
            print("OWNER KEY", t, k.get("key"))


if __name__ == "__main__":
    main(sys.argv[1].rstrip("/"))
