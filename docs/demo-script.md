# 3-minute demo script

**Before going on stage (T−10 min):** open the app (https://main.dmu9vgoho7rgs.amplifyapp.com, press **Demo shuru karein**), Odoo and ERPNext in three tabs, and close Odoo's "Customers" filter. Run `python scripts/e2e_cloud.py <url> <key> --no-migrate` once to warm the Lambdas and Bedrock. Have the QR code (`docs/qr-app.png`) on a slide.

| Time | Say | Do |
|---|---|---|
| 0:00–0:25 | "Pakistan ka karobar WhatsApp, Excel aur parchi pe chalta hai. ERP tab fail hota hai jab koi data type hi nahi karta. Pehle migration mein, phir roz." | Slide: a messy Excel + WhatsApp + parchi photo. |
| 0:25–1:20 | "Al-Noor Traders (fictional) ka sara data yahan dalo." | **Migrate** → *Use sample files* (or a judge's edited Excel) → wait about 20 s → **Data X-ray**: health 51 → 94; show 3 fixes (Bilal Store merge, "4.5k" → 4500, "do carton" → 2 ctn), each citing its source cell or line. "Approve ke baghair ERP mein kuch nahi likha jata." → **Approve**. |
| 1:20–1:45 | "Ek hi data, do ERPs, apni apni shakal mein." | Job done → open the **Odoo** link and the **ERPNext** link side by side (same customer, same receivable). |
| 1:45–2:15 | "Ab roz ka kaam: staff bas WhatsApp karta hai." | **Sync** → type (or the judge types) *"Rashid ko 10 Dalda 5kg diye 2650 ke rate pe, 2000 cash mila"* → draft entry → **Approve** → trust score updates → the record appears in the ERP. Optional: upload a parchi photo. |
| 2:15–2:45 | "Malik sawal poochta hai, apni zaban mein." | **Ask** → *"sab se zyada udhaar kis pe hai?"* → answer + chart + source links. "Number LLM nahi banata, code ERP se nikalta hai." |
| 2:45–3:00 | "AWS pe bana: Bedrock + Guardrails, Step Functions approval, Lambda, DynamoDB, KMS. Agla qadam: asli WhatsApp Business number, Urdu voice, aur 7 aur ERPs ke connectors live." | Architecture slide. |

## Fallbacks
- **Bedrock slow or failing:** the LLM cache in the dev server (`scripts/dev_server.py`, `.llm-cache/`) replays the sample run offline on a laptop at `http://127.0.0.1:8787` (key `dev`).
- **Migration takes too long:** show the job already finished from the rehearsal (Jobs list) and the ERP records.
- **ERP host is down:** show the X-ray and plan (computed before any ERP call), then the recorded video.
- **The judge's input is strange:** low-confidence items go to review instead of the ERP. Say so; that is the feature.
