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

variable "openfga_version" {
  description = "OpenFGA image tag on Lightsail; keep in step with CI's service container."
  type        = string
  default     = "v1.23.0"
}

variable "floci_openfga_url" {
  description = "The local OpenFGA container, as a Lambda running in Floci's containers sees it."
  type        = string
  default     = "http://host.containers.internal:8080"
}
