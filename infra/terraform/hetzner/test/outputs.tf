output "ipv4" {
  description = "The server's public IPv4: point DNS here and add the server to Coolify Cloud with it."
  value       = hcloud_primary_ip.ipv4.ip_address
}

output "ipv6" {
  description = "The server's public IPv6 address."
  value       = hcloud_server.app.ipv6_address
}

output "server" {
  description = "What was made."
  value = {
    id          = hcloud_server.app.id
    name        = hcloud_server.app.name
    server_type = hcloud_server.app.server_type
    location    = hcloud_server.app.location
    backups     = hcloud_server.app.backups
  }
}

output "ssh_command" {
  description = "How to log in."
  value       = "ssh -i ~/.ssh/hetzner/${var.name}/id_ed25519 root@${hcloud_primary_ip.ipv4.ip_address}"
}
