# ---- Access ------------------------------------------------------------------------------

variable "ssh_public_key" {
  description = <<-EOT
    The server's SSH key (made for this server only; see the README). You log in with it, and
    Coolify Cloud is given the same private key when the server is added there. Keys are
    written to the server once, when it is created.
  EOT
  type        = string

  validation {
    condition     = can(regex("^(ssh-ed25519|ecdsa-sha2-nistp256|ssh-rsa) [A-Za-z0-9+/=]+", var.ssh_public_key))
    error_message = "ssh_public_key must be an OpenSSH public key (ssh-ed25519 ... preferred)."
  }
}

# ---- Server ------------------------------------------------------------------------------

variable "name" {
  description = "The server's name, also the prefix of every resource's name."
  type        = string
  default     = "intentguard-test"
}

variable "environment" {
  description = "The environment label."
  type        = string
  default     = "test"
}

variable "server_type" {
  description = <<-EOT
    The Hetzner server type. cax11: 2 Ampere (ARM64) vCPU, 4 GB RAM, 40 GB disk. The stack's
    images build for ARM64 as they do on the Apple Silicon laptops it is developed on (CI builds
    x86). It uses about 2.5 GB; the swap file absorbs an image build. A change within the same
    architecture resizes the server in place (it is stopped for the resize); a change of
    architecture or location replaces it.
  EOT
  type        = string
  default     = "cax11"
}

variable "location" {
  description = "The Hetzner location. nbg1 (Nuremberg) had the cax11 when the server was made; fsn1 and hel1 are the others."
  type        = string
  default     = "nbg1"
}

variable "image" {
  description = "The OS image. Coolify supports Ubuntu LTS."
  type        = string
  default     = "ubuntu-24.04"
}

variable "swap_size" {
  description = "The swap file cloud-init makes at first boot (cloud-init's size syntax, such as 4G)."
  type        = string
  default     = "4G"

  validation {
    condition     = can(regex("^[1-9][0-9]*[MG]$", var.swap_size))
    error_message = "swap_size must look like 4G or 2048M."
  }
}

# ---- Protection --------------------------------------------------------------------------

variable "backups" {
  description = "Hetzner's daily server backups (seven kept, 20% of the server's price). Off for the test server."
  type        = bool
  default     = false
}

variable "protection" {
  description = <<-EOT
    Delete and rebuild protection on the server and its IPv4 address. A change that would
    replace the server then fails instead. To tear down, set false, apply, then destroy.
  EOT
  type        = bool
  default     = true
}
