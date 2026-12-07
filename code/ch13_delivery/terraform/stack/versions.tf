terraform {
  required_version = ">= 1.10"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 5.0" }
    azapi   = { source = "azure/azapi", version = "~> 2.14" }
  }
  # Partial configuration: each environment passes its own file, for example
  #   terraform init -backend-config=../envs/prod.backend.hcl
  backend "azurerm" {}
}

provider "azurerm" {
  features {}
  subscription_id                 = var.subscription_id
  storage_use_azuread             = true
  resource_provider_registrations = "none" # providers are registered once by the platform team
}

provider "azapi" {}
