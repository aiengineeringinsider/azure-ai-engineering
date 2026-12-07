output "resource_group" { value = azurerm_resource_group.this.name }
output "acr_login_server" { value = module.app.acr_login_server }
output "app_name" { value = "ca-${local.prefix}-api" }
output "app_fqdn" { value = module.app.app_fqdn }
output "environment_domain" { value = module.app.environment_domain }
output "log_analytics_workspace_id" { value = module.observability.workspace_customer_id }
output "project_endpoint" { value = module.foundry.project_endpoint }
