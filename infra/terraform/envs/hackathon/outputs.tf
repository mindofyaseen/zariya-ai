output "odoo_url" { value = module.compute_erp.odoo_url }
output "erpnext_url" { value = module.compute_erp.erpnext_url }
output "dolibarr_url" { value = module.compute_erp.dolibarr_url }
output "erp_instance_id" { value = module.compute_erp.instance_id }
output "admin_key" {
  value     = module.api.admin_key
  sensitive = true
}
output "uploads_bucket" { value = module.storage.bucket }
output "table_name" { value = module.data.table_name }
output "app_url" { value = module.web.url }
output "api_endpoint" { value = module.api.api_endpoint }
output "state_machine_arn" { value = module.workflow.state_machine_arn }
output "demo_key" {
  value     = module.api.demo_key
  sensitive = true
}
output "amplify_app_id" { value = module.web_amplify.app_id }
output "amplify_url" { value = module.web_amplify.url }
