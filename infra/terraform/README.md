# The test server (Terraform)

This folder holds one Hetzner Cloud server for testing and the thesis demo. Coolify Cloud
deploys this repository's Compose stack to it (ADR-0040). Terraform makes the machine and
everything around it; Coolify installs Docker and runs the application. AWS remains the target
for production (Phase 5, waiting for cost approval).

## What `hetzner/test` makes

| Resource | What it is |
|---|---|
| `hcloud_server.app` | `intentguard-test`: a CAX11 (2 Ampere ARM64 vCPU, 4 GB RAM, 40 GB disk, EUR 5.99 a month), Ubuntu 24.04, in Nuremberg (`nbg1`). The images build for ARM64 on it, as they do on the Apple Silicon laptops the stack is developed on; CI builds x86. Delete protection is on; Hetzner's backups are off (`backups = true` adds them, at 20% of the server's price). |
| `hcloud_primary_ip.ipv4` | The server's IPv4, as a resource of its own. It outlives the server, so DNS and Coolify's server entry stay right if the server is made again. |
| `hcloud_firewall.server` | SSH, HTTP and HTTPS from anywhere, as the other projects' servers. SSH takes keys only, and fail2ban bans repeated failures. |
| `hcloud_ssh_key.main` | The server's key: you log in with it, and Coolify Cloud is given the same private key. |

At first boot, cloud-init (`cloud-init.yaml.tftpl`):
- makes SSH key-only, with root by key alone;
- adds a 4 GB swap file (the stack uses about 2.5 GB, and an image build briefly needs more than 4 GB);
- turns on unattended security upgrades;
- installs fail2ban, which never bans Coolify.

## Before the first run

You need `terraform` 1.10 or later, `just` and `awscli`.

1. **The token.** Copy `infra/terraform/.env.example` to `infra/terraform/.env` (gitignored)
   and set `HCLOUD_TOKEN`. In the Hetzner Console, open the project, then Security, API
   tokens, and generate a Read & Write token. The `just tf-*` recipes load the file, so the
   token is never in a tfvars file, a plan or the state.
2. **The SSH key**, made for this server only:
   ```bash
   mkdir -p ~/.ssh/hetzner/intentguard-test
   ssh-keygen -t ed25519 -C "intentguard-test" -f ~/.ssh/hetzner/intentguard-test/id_ed25519 -N ""
   ```
3. **The variables.** Copy `hetzner/test/terraform.tfvars.example` to `terraform.tfvars`
   (gitignored) and set `ssh_public_key` to the key's `.pub`.
4. **The state.** It lives in the personal AWS account's `otomates-tfstate` bucket, under
   `intentguard/hetzner/test/`. Log in first: `aws sso login --profile personal`.

## Run

```bash
just tf-init      # providers and the S3 state
just tf-plan      # writes tfplan; read it
just tf-apply     # applies exactly that plan (billing starts)
just tf-output    # the IPv4 and the ssh command
```

Then:
1. **Coolify Cloud:** add the private key from step 2 (`coolify private-key add`), then the
   server with the IPv4, user `root` and port 22 (`coolify server add`). Choose "Validate Server & Install Docker Engine".
2. **DNS** (with a domain): point an `A` record at the IPv4.
3. **Deploy** this repository through Coolify.

`just tf-check` formats and validates with no backend and no credentials, as CI's
`terraform.yml` does. A push that changes only this folder runs that workflow and not the full
`ci.yml`.

## Changing it later

- **Changes in place:** `server_type` within one architecture (a resize; the server is stopped
  while it runs), the firewall, `backups`, `protection`, labels.
- **Replaced:** a change of `location` or of architecture (x86 to ARM). Turn `protection` off
  first (plan, apply), then make the change; the IPv4 is replaced with it (a new address).
- **Written once, then ignored:** the SSH key, cloud-init and the image. A change to any of them
  would replace the server and lose its data. To rotate the key, edit
  `/root/.ssh/authorized_keys` on the server (and give Coolify the new private key).

## Tearing down

Hetzner bills by the hour.

1. Set `protection = false`.
2. Run `just tf-plan && just tf-apply`.
3. Run `terraform -chdir=infra/terraform/hetzner/test destroy`, with `HCLOUD_TOKEN` exported.

The IPv4 goes with it.

## Security notes

- **Hetzner's firewall** sits in the network in front of the server, so it also covers the ports
  Docker publishes, which a host firewall such as `ufw` does not. Of the Compose stack's
  published ports, only 80 and 443 can be reached.
- **With 80 and 443 open to everyone,** two of IntentGuard's known gaps apply:
  - Behind the proxy, every visitor shares one login lockout.
  - `/internal/admin/` is reachable.

  Fix them in the application before giving testers the address.
