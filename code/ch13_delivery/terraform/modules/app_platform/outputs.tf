output "acr_login_server" { value = azurerm_container_registry.this.login_server }
output "acr_id" { value = azurerm_container_registry.this.id }
output "environment_id" { value = azurerm_container_app_environment.this.id }
output "environment_domain" { value = azurerm_container_app_environment.this.default_domain }
output "app_id" { value = azurerm_container_app.app.id }
output "app_fqdn" { value = azurerm_container_app.app.ingress[0].fqdn }
output "app_identity_principal_id" { value = azurerm_user_assigned_identity.app.principal_id }
output "app_identity_client_id" { value = azurerm_user_assigned_identity.app.client_id }
