variable "region" {
  type    = string
  default = "us-east-1"
}

variable "aws_profile" {
  type    = string
  default = "pa-rag"
}

variable "repository" {
  description = "The GitHub repository whose on-demand eval job may assume the role."
  type        = string
  default     = "sknutti/permission-aware-hr-assistant"
}

variable "environment" {
  description = "The GitHub environment the job runs in: the only subject the role trusts."
  type        = string
  default     = "evals"
}
