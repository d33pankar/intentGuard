# Remote state in the personal AWS account's versioned, private bucket, as the other projects'
# infrastructure keeps theirs (ADR-0040). Log in first: `aws sso login --profile personal`. S3-native
# locking, so no DynamoDB table.
terraform {
  backend "s3" {
    bucket       = "otomates-tfstate"
    key          = "intentguard/hetzner/test/terraform.tfstate"
    region       = "eu-central-1"
    profile      = "personal"
    encrypt      = true
    use_lockfile = true
  }
}
