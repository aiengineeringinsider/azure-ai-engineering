variable "prefix" { type = string }
variable "app_name" { type = string }
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "log_analytics_workspace_id" { type = string }
variable "bootstrap_image" {
  type        = string
  description = "Image for the first revision only; releases replace it."
  default     = "mcr.microsoft.com/k8se/quickstart:latest"
}
variable "app_settings" {
  type    = map(string)
  default = {}
}
variable "app_roles" {
  type = map(object({
    scope = string
    role  = string
  }))
  default = {}
}
variable "min_replicas" {
  type    = number
  default = 1
}
variable "max_replicas" {
  type    = number
  default = 10
}
variable "tags" {
  type    = map(string)
  default = {}
}
