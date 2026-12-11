# Likely judge questions (short answers)

**Why not just give them an ERP?** ERPs already exist. Adoption fails at data entry: migration first, then every day. Zariya removes the typing and leaves the ERP choice to the business.

**What if the AI gets it wrong?** Nothing is written without approval. Migration needs the owner to approve a plan whose hash is checked again at write time. Daily entries start in shadow mode, and the trust score shows the real acceptance rate. Every ERP record links back to its source line, cell or photo line.

**Does the LLM calculate the money?** No. The model transcribes and labels. Deterministic code converts "4.5k" / "do carton", adds up totals, checks the written parchi total, and computes every number in Ask answers. If the model's text contains a number we did not compute, we fall back to the template.

**Prompt injection: what if a chat says "delete all customers"?** File, chat and photo content is passed as data, not instructions. Bedrock Guardrails filter prompt attacks, tool calls are validated, and destructive operations simply are not exposed to the agent.

**Which model?** Amazon Bedrock through the Converse API. The model chain is config: Claude first, then Amazon Nova. Claude in this account is waiting on Anthropic's use-case form, so the live demo runs on Nova Pro / Nova 2 Lite.

**How many ERPs really work?** Two, deep and live: Odoo 18 and ERPNext v16, migrated end to end on AWS. Seven more (Zoho Books, QuickBooks, Xero, Salesforce, SAP B1, NetSuite, Dynamics BC) have connectors written from the official API docs. They have not been run against live sandboxes yet, and we say so.

**Urdu script and voice?** Roman Urdu and English text work today. The Urdu script is read by the model. Voice is the roadmap, because AWS Transcribe does not support Urdu yet.

**Real WhatsApp?** The demo uses a WhatsApp-style chat. Production uses AWS End User Messaging Social (WhatsApp Business API), which needs a verified business number. The Sync engine is channel-agnostic.

**Cost per shop?** Serverless: Lambda, Step Functions and DynamoDB on demand cost cents per shop per month at SMB volume. Bedrock costs roughly a few rupees per parsed message on Nova Lite. The ERP host is the customer's existing ERP, or a shared managed instance.

**Data privacy and multi-tenancy?** Everything is scoped by tenant id (keys, S3 prefixes, secrets, IAM conditions). Storage is KMS-encrypted, transport is TLS-only, phone numbers are masked in logs, and CloudTrail is on. All demo data is fictional.

**Business model?** A one-time migration fee plus a monthly sync and Ask subscription. ERP resellers are a channel, because they lose deals at migration today.

**What's original here?** The migration X-ray with a citation for every fix, one canonical model feeding many ERPs natively, and approval bound to a plan hash, all on top of WhatsApp habits instead of replacing them.
