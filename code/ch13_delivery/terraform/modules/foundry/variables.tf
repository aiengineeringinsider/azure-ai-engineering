variable "name" {
  type        = string
  description = "Foundry resource name; also the custom subdomain."
}
variable "resource_group_id" { type = string }
variable "location" { type = string }
variable "project_name" { type = string }
variable "project_description" {
  type    = string
  default = ""
}
variable "public_network_access" {
  type    = bool
  default = false
}
variable "tags" {
  type    = map(string)
  default = {}
}
variable "deployments" {
  description = "Deployment name => model settings. The name is what application code uses."
  type = map(object({
    model      = string
    version    = string
    sku        = optional(string, "GlobalStandard")
    capacity   = number
    rai_policy = optional(string, "Microsoft.DefaultV2")
  }))
}
