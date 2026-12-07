# Foundry resource, project, and model deployments with the azapi provider.
# azapi follows the ARM API version directly, so new Foundry properties are usable the
# day the API ships; the same resource in Bicep is code/ch07_foundry/infra/foundry.bicep.
terraform {
  required_providers {
    azapi = { source = "azure/azapi", version = "~> 2.14" }
  }
}

resource "azapi_resource" "account" {
  type      = "Microsoft.CognitiveServices/accounts@2025-06-01"
  name      = var.name
  parent_id = var.resource_group_id
  location  = var.location
  tags      = var.tags

  identity {
    type = "SystemAssigned"
  }

  body = {
    kind = "AIServices"
    sku  = { name = "S0" }
    properties = {
      customSubDomainName    = var.name
      allowProjectManagement = true
      disableLocalAuth       = true
      publicNetworkAccess    = var.public_network_access ? "Enabled" : "Disabled"
    }
  }
  response_export_values = ["properties.endpoint"]
}

resource "azapi_resource" "project" {
  type      = "Microsoft.CognitiveServices/accounts/projects@2025-06-01"
  name      = var.project_name
  parent_id = azapi_resource.account.id
  location  = var.location
  tags      = var.tags

  identity {
    type = "SystemAssigned"
  }

  body = {
    properties = { displayName = var.project_name, description = var.project_description }
  }
}

# One resource per deployment, keyed by the name application code uses. The account accepts
# one deployment change at a time; if a plan adds several and ARM answers 409 Conflict,
# re-run apply (or apply with -parallelism=1 for that change).
resource "azapi_resource" "deployment" {
  for_each  = var.deployments
  type      = "Microsoft.CognitiveServices/accounts/deployments@2025-06-01"
  name      = each.key
  parent_id = azapi_resource.account.id

  body = {
    sku = { name = each.value.sku, capacity = each.value.capacity }
    properties = {
      model                = { format = "OpenAI", name = each.value.model, version = each.value.version }
      versionUpgradeOption = "NoAutoUpgrade"
      raiPolicyName        = each.value.rai_policy
    }
  }

  lifecycle {
    # A model version change is a release: it goes through evaluation, never an in-place drift fix.
    precondition {
      condition     = each.value.version != ""
      error_message = "Pin a model version for deployment ${each.key}."
    }
  }
}
