output "odoo_url" { value = module.compute_erp.odoo_url }
output "erpnext_url" { value = module.compute_erp.erpnext_url }
output "erp_instance_id" { value = module.compute_erp.instance_id }
output "uploads_bucket" { value = module.storage.bucket }
output "table_name" { value = module.data.table_name }
