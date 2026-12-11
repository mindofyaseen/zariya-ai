variable "region" {
  type    = string
  default = "us-east-1"
}
variable "name" {
  type    = string
  default = "unseen"
}
variable "demo_tenant_id" {
  type    = string
  default = "demo-karachi-traders"
}
variable "erp_instance_type" {
  type    = string
  default = "t3.xlarge"
}
variable "saas_erps" {
  type    = list(string)
  default = ["zoho_books", "quickbooks", "xero", "salesforce", "sap_b1", "netsuite", "dynamics_bc"]
}

# Model chains: first available wins (no model ids hardcoded in code). Claude first, Amazon Nova as fallback.
variable "models_strong" {
  type    = string
  default = "us.anthropic.claude-opus-4-6-v1,us.anthropic.claude-opus-4-5-20251101-v1:0,us.amazon.nova-pro-v1:0"
}
variable "models_fast" {
  type    = string
  default = "us.amazon.nova-2-lite-v1:0,us.amazon.nova-pro-v1:0"
}
