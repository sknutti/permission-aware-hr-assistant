variable "region" {
  type    = string
  default = "us-east-1"
}

variable "aws_profile" {
  type    = string
  default = "pa-rag"
}

variable "subject_prefix" {
  description = <<-EOT
    The OIDC subject prefix of the repository whose on-demand eval job may assume the role. The
    repo uses GitHub's immutable subjects (owner and repo ids beside the names), so read it with
    `gh api repos/OWNER/REPO/actions/oidc/customization/sub` (sub_claim_prefix).
  EOT
  type        = string
  default     = "repo:sknutti@334122/permission-aware-hr-assistant@1462037528"
}

variable "environment" {
  description = "The GitHub environment the job runs in: the only subject the role trusts."
  type        = string
  default     = "evals"
}
