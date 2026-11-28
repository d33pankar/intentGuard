# The IntentGuard test server: one Hetzner VM that Coolify Cloud deploys the Compose stack to.
# Terraform makes the machine, its address, its key and its firewall; Coolify installs Docker
# and runs the application. See infra/terraform/README.md for the steps around it (ADR-0040).

locals {
  labels = {
    project     = "intentguard"
    environment = var.environment
    managed_by  = "terraform"
  }
}

# ---- Key -----------------------------------------------------------------------------------
# One key: yours, which Coolify Cloud is also given when the server is added there.

resource "hcloud_ssh_key" "main" {
  name       = "${var.name}-key"
  public_key = var.ssh_public_key
  labels     = local.labels
}

# ---- Firewall ------------------------------------------------------------------------------
# SSH, HTTP and HTTPS from anywhere, as the other projects' servers have: SSH takes keys only
# (cloud-init) and fail2ban bans repeated failures, and Coolify Cloud connects from its own
# addresses. Hetzner's firewall sits in the network, in front of the server, so it also covers
# the ports Docker publishes (which a host firewall such as ufw does not): Compose's other
# published ports (Mailpit, the database on loopback) stay unreachable.

resource "hcloud_firewall" "server" {
  name   = "${var.name}-firewall"
  labels = local.labels

  rule {
    direction   = "in"
    protocol    = "tcp"
    port        = "22"
    source_ips  = ["0.0.0.0/0", "::/0"]
    description = "SSH (you and Coolify Cloud)"
  }

  rule {
    direction   = "in"
    protocol    = "tcp"
    port        = "80"
    source_ips  = ["0.0.0.0/0", "::/0"]
    description = "HTTP (redirects, Let's Encrypt)"
  }

  rule {
    direction   = "in"
    protocol    = "tcp"
    port        = "443"
    source_ips  = ["0.0.0.0/0", "::/0"]
    description = "HTTPS"
  }
}

# ---- Address -------------------------------------------------------------------------------
# A primary IPv4 of its own outlives the server, so DNS and Coolify's server entry stay right
# if the server is ever made again.

resource "hcloud_primary_ip" "ipv4" {
  name              = "${var.name}-ipv4"
  type              = "ipv4"
  location          = var.location
  auto_delete       = false
  delete_protection = var.protection
  labels            = local.labels
}

# ---- Server --------------------------------------------------------------------------------

resource "hcloud_server" "app" {
  name        = var.name
  server_type = var.server_type
  image       = var.image
  location    = var.location

  ssh_keys     = [hcloud_ssh_key.main.id]
  firewall_ids = [hcloud_firewall.server.id]

  user_data = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    swap_size = var.swap_size
  })

  public_net {
    ipv4_enabled = true
    ipv4         = hcloud_primary_ip.ipv4.id
    ipv6_enabled = true
  }

  backups            = var.backups
  delete_protection  = var.protection
  rebuild_protection = var.protection

  labels = local.labels

  lifecycle {
    # Keys, first-boot setup and the image only matter when the server is made; a later change
    # to any of them would replace the server and lose its data. Change them on the server.
    ignore_changes = [ssh_keys, user_data, image]
  }
}
