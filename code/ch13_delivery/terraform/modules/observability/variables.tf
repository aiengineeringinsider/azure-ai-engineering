variable "prefix" { type = string }
variable "resource_group_name" { type = string }
variable "location" { type = string }
variable "retention_days" {
  type    = number
  default = 90
}
variable "daily_quota_gb" {
  type    = number
  default = 20
}
variable "tags" {
  type    = map(string)
  default = {}
}
