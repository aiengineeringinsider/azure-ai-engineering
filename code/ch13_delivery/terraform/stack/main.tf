locals {
  prefix = "${var.workload}-${var.environment}"
  tags = {
    workload    = var.workload
    environment = var.environment
    owner       = var.owner
    managed_by  = "terraform"
  }
}

resource "azurerm_resource_group" "this" {
  name     = "rg-${local.prefix}"
  location = var.location
  tags     = local.tags
}

module "observability" {
  source              = "../modules/observability"
  prefix              = local.prefix
  resource_group_name = azurerm_resource_group.this.name
  location            = var.location
  retention_days      = var.environment == "prod" ? 90 : 30
  tags                = local.tags
}

module "foundry" {
  source                = "../modules/foundry"
  name                  = var.foundry_name
  resource_group_id     = azurerm_resource_group.this.id
  location              = var.location
  project_name          = var.workload
  project_description   = "Project 4 production AI deployment platform (${var.environment})"
  public_network_access = var.environment != "prod" # prod uses private endpoints (Chapter 5)
  deployments           = var.deployments
  tags                  = local.tags
}

module "app" {
  source                     = "../modules/app_platform"
  prefix                     = local.prefix
  app_name                   = "ca-${local.prefix}-api"
  resource_group_name        = azurerm_resource_group.this.name
  location                   = var.location
  log_analytics_workspace_id = module.observability.workspace_id
  min_replicas               = var.min_replicas
  tags                       = local.tags
  app_settings = {
    OPENAI_BASE_URL                       = module.foundry.openai_base_url
    PROJECT_ENDPOINT                      = module.foundry.project_endpoint
    CHAT_DEPLOYMENT                       = var.active_chat_deployment
    APPLICATIONINSIGHTS_CONNECTION_STRING = module.observability.connection_string
  }
  app_roles = {
    openai = { scope = module.foundry.id, role = "Cognitive Services OpenAI User" }
    telemetry = {
      scope = module.observability.app_insights_id
      role  = "Monitoring Metrics Publisher"
    }
  }
}

check "active_deployment_exists" {
  assert {
    condition     = contains(keys(var.deployments), var.active_chat_deployment)
    error_message = "active_chat_deployment must name one of the deployments."
  }
}
