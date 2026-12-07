output "id" { value = azapi_resource.account.id }
output "name" { value = azapi_resource.account.name }
output "principal_id" { value = azapi_resource.account.identity[0].principal_id }
output "project_id" { value = azapi_resource.project.id }
output "project_principal_id" { value = azapi_resource.project.identity[0].principal_id }
output "openai_base_url" { value = "https://${var.name}.openai.azure.com/openai/v1/" }
output "project_endpoint" { value = "https://${var.name}.services.ai.azure.com/api/projects/${var.project_name}" }
output "deployment_names" { value = keys(azapi_resource.deployment) }
