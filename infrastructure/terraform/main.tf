terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.0" }
  }
}

variable "prefix" { default = "healthcare-claims" }
variable "region" { default = "ap-south-1" }

provider "aws" { region = var.region }

locals {
  buckets = { for layer in ["bronze", "silver", "gold"] : layer => "${var.prefix}-${layer}-${data.aws_caller_identity.me.account_id}" }
}

data "aws_caller_identity" "me" {}

resource "aws_s3_bucket" "layer" {
  for_each = local.buckets
  bucket   = each.value
}

resource "aws_s3_bucket_versioning" "layer" {
  for_each = local.buckets
  bucket   = aws_s3_bucket.layer[each.key].id
  versioning_configuration { status = "Enabled" }
}

resource "aws_glue_catalog_database" "claims" { name = replace(var.prefix, "-", "_") }

resource "aws_iam_role" "glue" {
  name = "${var.prefix}-glue"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Principal = { Service = "glue.amazonaws.com" }, Action = "sts:AssumeRole" }]
  })
}

resource "aws_iam_role_policy_attachment" "glue_service" {
  role       = aws_iam_role.glue.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSGlueServiceRole"
}

resource "aws_iam_role_policy" "glue_s3" {
  name = "${var.prefix}-glue-s3"
  role = aws_iam_role.glue.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject", "s3:ListBucket", "s3:DeleteObject"]
      Resource = concat([for b in aws_s3_bucket.layer : b.arn], [for b in aws_s3_bucket.layer : "${b.arn}/*"])
    }]
  })
}

resource "aws_glue_job" "claims" {
  name         = "${var.prefix}-transform"
  role_arn     = aws_iam_role.glue.arn
  glue_version = "4.0"
  worker_type  = "G.1X"
  number_of_workers = 2
  command {
    script_location = "s3://${local.buckets["bronze"]}/scripts/glue_claims_job.py"
    python_version  = "3"
  }
  default_arguments = {
    "--bronze_path" = "s3://${local.buckets["bronze"]}"
    "--silver_path" = "s3://${local.buckets["silver"]}"
  }
}

resource "aws_athena_workgroup" "claims" {
  name = "${var.prefix}-wg"
  configuration {
    enforce_workgroup_configuration = true
    result_configuration { output_location = "s3://${local.buckets["gold"]}/athena-results/" }
  }
}

output "buckets" { value = local.buckets }
