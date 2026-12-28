terraform {
  required_version = ">= 1.11"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.75"
    }
  }
  backend "s3" {
    bucket       = "p3-irops-tfstate-986724427840"
    key          = "platform/terraform.tfstate"
    region       = "ap-south-1"
    profile      = "p1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region              = var.region
  profile             = "p1"
  allowed_account_ids = [var.expected_account_id]
  default_tags {
    tags = { project = "p3-irops-recovery", owner = "noufa", ttl = "ephemeral" }
  }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "expected_account_id" {
  type    = string
  default = "986724427840"
}

variable "image_uri" {
  description = "Engine image (immutable tag = commit sha) pushed by CI"
  type        = string
}

variable "loop_enabled" {
  description = "Advance the digital twin automatically (one operating hour per execution)"
  type        = bool
  default     = false
}

variable "loop_every_minutes" {
  description = "Wall-clock minutes per twin hour when the loop is enabled"
  type        = number
  default     = 4
}

variable "copilot_model" {
  type    = string
  default = "apac.amazon.nova-lite-v1:0"
}

data "aws_caller_identity" "me" {}
data "aws_region" "current" {}

locals {
  name = "p3-irops"
  acct = data.aws_caller_identity.me.account_id
}
