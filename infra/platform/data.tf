# Encryption, the twin's data (network, state, plans, ledger) and the live operations table.

resource "aws_kms_key" "irops" {
  description             = "p3-irops data, state, queues and logs"
  enable_key_rotation     = true
  deletion_window_in_days = 7
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Sid = "Account", Effect = "Allow", Principal = { AWS = "arn:aws:iam::${local.acct}:root" }, Action = "kms:*", Resource = "*" },
      { Sid = "Logs", Effect = "Allow", Principal = { Service = "logs.${data.aws_region.current.region}.amazonaws.com" },
      Action = ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"], Resource = "*" },
      { Sid = "EventsToSqs", Effect = "Allow", Principal = { Service = "events.amazonaws.com" },
      Action = ["kms:GenerateDataKey", "kms:Decrypt"], Resource = "*" },
    ]
  })
}

resource "aws_kms_alias" "irops" {
  name          = "alias/${local.name}"
  target_key_id = aws_kms_key.irops.key_id
}

resource "aws_s3_bucket" "data" {
  bucket        = "${local.name}-data-${local.acct}"
  force_destroy = true
}

resource "aws_s3_bucket_versioning" "data" {
  bucket = aws_s3_bucket.data.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = "aws:kms"
      kms_master_key_id = aws_kms_key.irops.arn
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    id     = "expire-run-scratch"
    status = "Enabled"
    filter { prefix = "runs/" }
    expiration { days = 2 }
    noncurrent_version_expiration { noncurrent_days = 1 }
  }
  rule {
    id     = "trim-old-state-versions"
    status = "Enabled"
    filter { prefix = "twin/" }
    noncurrent_version_expiration { noncurrent_days = 3 }
  }
}

resource "aws_s3_bucket_policy" "data_tls" {
  bucket = aws_s3_bucket.data.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "DenyInsecureTransport", Effect = "Deny", Principal = "*", Action = "s3:*"
      Resource  = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
}

# Single table: CLOCK, LEASE, KPI, LEDGER head, ADVISORY#..., FLIGHT#<no>/<date>
resource "aws_dynamodb_table" "ops" {
  name         = "${local.name}-ops"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "sk"
  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  point_in_time_recovery { enabled = true }
  server_side_encryption {
    enabled     = true
    kms_key_arn = aws_kms_key.irops.arn
  }
}

# Advisories the validator rejected wait here for a human (and a DLQ behind it).
resource "aws_sqs_queue" "review_dlq" {
  name                      = "${local.name}-advisory-review-dlq"
  kms_master_key_id         = aws_kms_key.irops.id
  message_retention_seconds = 1209600
}

resource "aws_sqs_queue" "review" {
  name                       = "${local.name}-advisory-review"
  kms_master_key_id          = aws_kms_key.irops.id
  visibility_timeout_seconds = 300
  redrive_policy             = jsonencode({ deadLetterTargetArn = aws_sqs_queue.review_dlq.arn, maxReceiveCount = 5 })
}
