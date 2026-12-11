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
