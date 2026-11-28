terraform {
  # 1.10 brings S3-native state locking (`use_lockfile`), which backend.tf uses.
  required_version = ">= 1.10"

  required_providers {
    hcloud = {
      source  = "hetznercloud/hcloud"
      version = "~> 1.70"
    }
  }
}

# The token comes from the HCLOUD_TOKEN environment variable (infra/terraform/.env, loaded
# by the just recipes), never from a variable: it then never sits in a tfvars file, a plan file or the
# state.
provider "hcloud" {}
