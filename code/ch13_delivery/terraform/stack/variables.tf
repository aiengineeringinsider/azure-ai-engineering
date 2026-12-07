variable "subscription_id" { type = string }
variable "environment" {
  type = string
  validation {
    condition     = contains(["dev", "test", "prod"], var.environment)
    error_message = "environment must be dev, test, or prod."
  }
}
variable "location" {
  type    = string
  default = "swedencentral"
}
variable "workload" {
  type    = string
  default = "ragchat"
}
variable "foundry_name" {
  type        = string
  description = "Globally unique; becomes <name>.openai.azure.com."
}
variable "deployments" {
  type = map(object({
    model      = string
    version    = string
    sku        = optional(string, "GlobalStandard")
    capacity   = number
    rai_policy = optional(string, "Microsoft.DefaultV2")
  }))
}
variable "active_chat_deployment" {
  type        = string
  description = "Deployment the app uses. Changing it is a release (Section 13.5)."
}
variable "min_replicas" {
  type    = number
  default = 1
}
variable "owner" { type = string }
