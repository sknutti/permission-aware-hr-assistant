variable "region" {
  type    = string
  default = "us-east-1"
}

variable "aws_profile" {
  description = "AWS CLI profile for the aws workspace."
  type        = string
  default     = "pa-rag"
}

variable "floci_endpoint" {
  type    = string
  default = "http://localhost:4566"
}

variable "name" {
  description = "Prefix for resource names."
  type        = string
  default     = "pa-hr"
}
