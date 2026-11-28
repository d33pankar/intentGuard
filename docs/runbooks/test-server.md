# Runbook: the test server

ADR-0040. One Hetzner server, `intentguard-test`, that Coolify Cloud deploys the Compose stack
to: a CAX11 (2 ARM64 vCPU, 4 GB RAM, 4 GB swap, 40 GB disk) in Nuremberg (`nbg1`), at
`46.225.191.61`. Terraform made it (`infra/terraform/README.md`). It is for testing and the
thesis demo. It is not production: no backups, no real mail, one server.

Coolify deploys `infra/compose.yaml`, the same file a laptop and CI run. Nothing in it is
mounted from the repository, and every setting that differs on the server is a variable with
a laptop's value as its default.

| | Phase 1 (now) | Phase 2 (later) |
|---|---|---|
| The way in | Coolify's Traefik on 80 and 443, with Let's Encrypt | Cloudflare's tunnel alone; 80 and 443 closed |
| The address | `https://<name>.46.225.191.61.sslip.io` | `https://intentguard.<domain>` |
| The request's path | browser, Traefik, Caddy, api | Cloudflare, cloudflared, (Traefik,) Caddy, api |
| Who names the client | Traefik, in `X-Forwarded-For` | Cloudflare, in `CF-Connecting-IP` |
| `TRUSTED_EDGE` | `proxy` (the default) | `cloudflare` |

Five things hold in both phases. [Check the edge](#check-the-edge) proves the first three on
the server, and [Check what each container holds](#check-what-each-container-holds) the last:

- **The admin (`/internal/admin/`) answers no request that came through a proxy, and none
  that asks for the public name.** You reach it through an SSH tunnel, as `localhost`.
  Everyone else gets a 404.
- **Failed logins are limited for each visitor and for each account.** Ten in a minute from
  one address refuse that address, and five in five minutes at one account refuse that
  account, from anywhere. Caddy works the visitor's address out and hands it to the API in
  `X-Real-IP`; the API reads nothing else.
- **Every answer carries the security headers**, the web app's pages too, and none says
  what runs behind the proxy (no `Server`, no `X-Powered-By`; `Via: 1.1 Caddy` stays).
- **A public deployment refuses the dev-only defaults.** With a `PUBLIC_URL` that is not this
  machine, the API, the workers and `migrate` stop at start if a secret is still the one in
  the repository, and Mailpit stops without a password.
- **No container holds a secret it does not use**, although Coolify hands every variable to
  every container (next section).

SSH throughout: `ssh -i ~/.ssh/hetzner/intentguard-test/id_ed25519 root@46.225.191.61`
(`just tf-output` prints it).

## What Coolify does with the Compose file

Read from Coolify's source (v4.7.9, and v4.7.6 for the `environment` rules) and docs; it
explains several steps below.

- **Every variable of the application reaches every container, and the Compose file takes
  the secrets back.** Coolify writes all of them to one `.env` and adds it to each service as
  an `env_file`. Left at that, `web`, `caddy` and `mailpit` held the database passwords and
  the secret key, on one network with the database. Compose ranks a service's `environment`
  above its `env_file`, so every service in `infra/compose.yaml` names the five secrets
  below with the placeholder `withheld`, and gets the ones it uses under another name, the
  one its process reads, built for it alone. Three rules follow. The first is yours to
  keep; `infra/withheld_check.py` holds the file to the other two in CI:
  - **A secret goes into Coolify under its name in the table below and no other.** A
    variable added under a name a process reads (`DJANGO_SECRET_KEY`, `DATABASE_URL`,
    `OWNER_DATABASE_URL`, `CREDENTIALS_KEYS`) reaches every container, and the ones that
    read it use it.
  - **The placeholder is a word.** Coolify replaces an empty value in `environment` with
    the variable it stores under that name, and Compose resolves a missing one from the
    `.env`: either would hand the secret back.
  - **`db` is the one exception**: its role script reads the two role passwords under the
    very names you set them by.

  What must stay out whatever happens is still not a variable at all: the database's
  superuser has no password (below).
- **A variable with a default is created holding that default.** `${COMPOSE_DJANGO_SECRET_KEY:-...}`
  appears in Coolify filled in with the repository's key. Overwrite every secret. A deployment
  that still has one does not start, and says which.
- **A service without `restart` gets `unless-stopped`; one that says `"no"` is left out of the
  application's health.** `migrate` says `"no"`: it runs once per deployment and is listed as
  exited, which is right.
- **There is no checkout at run time.** Coolify builds in a helper container and starts the
  stack from its own directory, so a file mounted from the repository would be an empty
  directory. The Caddyfile, the role scripts and Mailpit's start-up check are inside images
  (`infra/docker/caddy.Dockerfile`, `postgres.Dockerfile`, `mailpit.Dockerfile`).
- **The images are built on the server**, for ARM64, one deployment at a time. The API image
  is built once (`migrate` builds `intentguard-api`; the api and the workers run it).

## Create the application

In Coolify: the project, **+ New**, **Private Repository (with GitHub App)**, then:

| Field | Value |
|---|---|
| Repository | `karprabha/intentguard-v2` |
| Branch | `main` |
| Build Pack | Docker Compose |
| Base Directory | `/infra` |
| Docker Compose Location | `/compose.yaml` |
| Server | `hetzner-intentguard-test` |

Leave **Preserve Repository During Deployment** off (nothing is mounted from it), **Raw
Compose Deployment** off (Coolify writes the proxy labels), and **Connect to Predefined
Network** off. Auto-deploy on push stays on. Do not deploy yet: set the variables first, so
the database's volume is made with the real passwords.

## Variables

Set these under **Environment Variables** before the first deployment. Untick **Available at
Buildtime** on each ("Build Variable" in older versions): no image reads one at build time.

| Variable | Secret | Value |
|---|---|---|
| `PUBLIC_URL` | no | The address in the browser, exactly as the Caddy domain below, with no path: `https://<name>.46.225.191.61.sslip.io`. One value: allowed hosts, CSRF and the links in mails follow it |
| `ALLOW_INSECURE_COOKIES` | no | `false` |
| `COMPOSE_DJANGO_SECRET_KEY` | yes | `openssl rand -hex 32` |
| `INTENTGUARD_OWNER_PASSWORD` | yes | `openssl rand -hex 24` (letters, digits and `. _ ~ -` only: it goes into a URL as written) |
| `INTENTGUARD_APP_PASSWORD` | yes | `openssl rand -hex 24`, a different one |
| `MAILPIT_UI_AUTH` | yes | `<user>:<password>`, the password from `openssl rand -hex 16`. Whoever has it reads every invitation and password reset |
| `COMPOSE_CREDENTIALS_KEYS` | yes | Empty: LLM scorers are off. To switch them on, the key that `docker exec "$(docker ps -qf name=^api-)" python manage.py rotate_credentials --new-key` prints (`docs/runbooks/llm-providers.md`; there the setting is `CREDENTIALS_KEYS`, which is what the api and the llm-worker are handed it as) |
| `CADDY_PORT` | no | `8088`. The default, 8080, is taken on the server: Coolify's Traefik publishes it (its stock configuration) |
| `WORKER_WARM_SCORERS` | no | `baseline` keeps the stack near 1 GB at rest and skips a 740 MB download. Empty warms the zero-shot model too (about 2.5 GB at rest) |

Leave the rest at their defaults, whether Coolify lists them or not (it lists what a
service's environment names; add one by hand to change it): `BIND_ADDRESS` (`127.0.0.1`),
`MAILPIT_PORT` (`8025`), `POSTGRES_PORT` (`5432`), `TRUSTED_EDGE` (`proxy`),
`ADMIN_ALLOWED_CIDRS` (`private_ranges`), `DEFAULT_FROM_EMAIL`, `GUARD_SET`, the worker
settings, `OTEL_ENABLED`, and `LLM_ALLOWED_HOSTS` empty (LLM scorers off).

Coolify made a variable `CREDENTIALS_KEYS` from the Compose file as it was before
2026-11-28, and keeps it although the file no longer names it. **Delete it**, empty as it
is: a value put there would reach every container, and the five that run Django would all
read it. The keys go into `COMPOSE_CREDENTIALS_KEYS`.

So on the server Caddy listens on `127.0.0.1:8088`, Mailpit's web UI on `127.0.0.1:8025` and
Postgres on `127.0.0.1:5432`. Nothing but Coolify's Traefik (over the stack's network), an SSH
tunnel and, in phase 2, cloudflared reaches them. Hetzner's firewall would stop anything else
anyway.

There is no variable for the database's superuser. A volume this stack makes leaves
`intentguard` with no password, so nothing connects as it over the network; you reach it
through the container's socket (`docker exec ... psql -U intentguard`), as every command below
does.

## Domains

Under **Domains**, one for each of two services. The port after the colon is the container's,
for Traefik; the public address has none.

| Service | Domain |
|---|---|
| `caddy` | `https://<name>.46.225.191.61.sslip.io:80` |
| `mailpit` | `https://mail-<name>.46.225.191.61.sslip.io:8025` |

Keep **Redirect HTTP to HTTPS** on in phase 1. Give `mailpit` its domain only once
`MAILPIT_UI_AUTH` is set. No other service gets a domain.

## The first deployment

Press **Deploy** and follow the deployment log.

- **Time and memory.** Measured on an ARM64 laptop with nothing cached: the API image took 116
  seconds and at most 1.2 GB of memory, the web image 113 seconds and at most 1.7 GB, the
  other three 7 seconds together. Compose builds them at once (`COMPOSE_PARALLEL_LIMIT=1` did
  not change that when tried), so the build may need about 3 GB for a moment. The first deployment has the
  server to itself. A later one builds while the stack runs, and may reach into the swap; it
  is slow then, not broken. On two cores expect the builds to take several times as long.
- **What to watch for.** `migrate` runs and exits 0. `mailpit` and `api` become healthy. If the
  log ends with `dependency failed to start`, read that container's log:

  | In the log of | Message | Do |
  |---|---|---|
  | `migrate`, `api`, a worker | `... is a public deployment, and it still has dev-only settings: ...` | Set each variable it names, then redeploy |
  | `mailpit` | `PUBLIC_URL names a public host and MAILPIT_UI_AUTH is empty` | Set `MAILPIT_UI_AUTH`, then redeploy |
  | `migrate` | `password authentication failed` | The volume was made with other passwords: see [Passwords](#passwords) |
  | `caddy` (does not start) | `Bind for 127.0.0.1:8080 failed: port is already allocated` | Set `CADDY_PORT=8088` |
  | `caddy` | `File to import not found: client_...` | `TRUSTED_EDGE` is neither `proxy` nor `cloudflare` |

- **Disk.** 40 GB, and every deployment leaves the images it replaced (about 1.7 GB when both
  application images changed) and build cache behind. In Coolify: **Servers**, the server,
  **Docker Cleanup**: keep the daily schedule, and set **Cleanup trigger** to **Run on every
  schedule**. Keep **unused volumes**: the database, the raw objects and the model cache are
  volumes, and a stopped stack's volumes count as unused.

Then, once, tighten the schema owner (a deployment does not create databases; a laptop's
owner does, for the tests):

```bash
docker exec "$(docker ps -qf name=^db-)" psql -v ON_ERROR_STOP=1 --no-psqlrc \
  -v owner_createdb=off -v set_passwords=off -U intentguard -d intentguard \
  -f /etc/intentguard/postgres/roles.sql
```

Run the same command after any deployment whose migrations made or replaced a view
(ADR-0038).

## Check what each container holds

On the server, after a deployment and after any change to the variables. It prints names,
never a value: for each container, how many of the five secrets it names, which of them
are something else than the placeholder, and which of the names a process reads hold
anything.

```bash
raw='COMPOSE_DJANGO_SECRET_KEY|COMPOSE_CREDENTIALS_KEYS|INTENTGUARD_OWNER_PASSWORD|INTENTGUARD_APP_PASSWORD|MAILPIT_UI_AUTH'
read_by_a_process='DJANGO_SECRET_KEY|DATABASE_URL|OWNER_DATABASE_URL|CREDENTIALS_KEYS|MP_UI_AUTH'
for c in $(docker ps -a --format '{{.Names}}' | grep -E '^(db|mailpit|migrate|api|worker|shadow-worker|llm-worker|web|caddy)-' | sort); do
  env="$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$c")"
  echo "$c"
  echo "  names $(grep -cE "^($raw)=" <<<"$env") of 5; not withheld: $(grep -E "^($raw)=" <<<"$env" | grep -v '=withheld$' | cut -d= -f1 | xargs)"
  echo "  holds: $(grep -E "^($read_by_a_process)=." <<<"$env" | cut -d= -f1 | xargs)"
done
```

Every container must say `names 5 of 5`. The rest must read:

| Container | not withheld | holds |
|---|---|---|
| `db` | `INTENTGUARD_OWNER_PASSWORD INTENTGUARD_APP_PASSWORD` | nothing |
| `mailpit` | nothing | `MP_UI_AUTH` |
| `migrate` (exited) | nothing | `DJANGO_SECRET_KEY OWNER_DATABASE_URL` |
| `api`, `llm-worker` | nothing | `DJANGO_SECRET_KEY DATABASE_URL`, and `CREDENTIALS_KEYS` once LLM scorers are on |
| `worker`, `shadow-worker` | nothing | `DJANGO_SECRET_KEY DATABASE_URL` |
| `web`, `caddy` | nothing | nothing |

Anything else is a secret where it should not be:

| What you see | Why | Do |
|---|---|---|
| A container names fewer than 5 | The deployed file is older than 2026-11-28, or a service was added without the placeholders | Deploy `main`; a new service merges `x-withheld` in `infra/compose.yaml` (CI refuses one that does not) |
| A name is `not withheld` outside `db` | The file Coolify deployed is not `main`'s `infra/compose.yaml` | Compare the Compose file Coolify shows for the application with the repository's; redeploy `main` |
| `web`, `caddy`, `mailpit` or `db` holds a name a process reads, or `worker`, `shadow-worker` or `migrate` holds `CREDENTIALS_KEYS` | A variable was added in Coolify under that name | Delete it there, set the secret under its name in [Variables](#variables), redeploy |

`python3 infra/withheld_check.py` on a laptop renders the same file as Coolify runs it,
with made-up secrets, and says where each ends up; CI's `docker` job runs it.

## The owner and the demo data

On the server. The passwords are yours, never the e2e defaults of the `justfile`; `read -s`
keeps them out of the shell's history.

```bash
read -rsp "owner password: " OWNER_PASSWORD; echo
read -rsp "reviewer password: " REVIEWER_PASSWORD; echo
docker exec "$(docker ps -qf name=^api-)" python manage.py bootstrap \
  --email <you>@<your domain> --password "$OWNER_PASSWORD" \
  --org-name "IntentGuard Lab" --org-slug lab \
  --reviewer-email <reviewer>@<your domain> --reviewer-password "$REVIEWER_PASSWORD"
unset OWNER_PASSWORD REVIEWER_PASSWORD

# Demo cards, customers and calls, and the candidate model; waits for the worker to score them.
docker exec "$(docker ps -qf name=^api-)" python manage.py seed_demo --org-slug lab --candidate
```

Twelve characters or more, from a password manager. `bootstrap` is idempotent: run again with
the same email, it reuses the account. Everyone else joins by invitation, and the invitation
is a mail in Mailpit.

## The admin, through an SSH tunnel

```bash
ssh -i ~/.ssh/hetzner/intentguard-test/id_ed25519 -N -L 8089:127.0.0.1:8088 root@46.225.191.61
```

Then open `http://localhost:8089/internal/admin/` in Chrome or Firefox and sign in as the
owner. Safari does not keep a `Secure` cookie on `http://localhost`, and the session cookie is
one. 8089 is free on a laptop whose own stack holds 8088.

The tunnel reaches Caddy's port directly and the browser asks for `localhost`: no forwarding
header, and this machine's name. That is what the admin answers; use `localhost` or
`127.0.0.1` in the address bar, not a name of your own for it. To let an address in through
the public name instead, list it in `ADMIN_ALLOWED_CIDRS` (keep `private_ranges` in the list,
for the tunnel): `private_ranges 203.0.113.7/32`. Never `0.0.0.0/0`. A request a proxy passed
on for a private address is refused whatever the list says.

## Mailpit

`https://mail-<name>.46.225.191.61.sslip.io`, with the user and password of
`MAILPIT_UI_AUTH`. Nothing is delivered: open the mail and pass its link on. Mailpit keeps the
mails in a temporary store, so a redeploy empties it. A link from a mail that is gone still
works.

## Check the edge

From outside, with any machine:

```bash
URL=https://<name>.46.225.191.61.sslip.io
curl -s -o /dev/null -w '%{http_code}\n' $URL/api/v1/health            # 200
curl -sI $URL/api/v1/health | grep -i strict-transport-security        # present: Django sees https
curl -sI $URL/login | grep -ciE '^(strict-transport-security|x-content-type-options|referrer-policy|x-frame-options|permissions-policy|cross-origin-opener-policy):'   # 6: a page carries them all
curl -sI $URL/login | grep -ciE '^x-powered-by:'                       # 0: and does not say what runs behind
curl -s -o /dev/null -w '%{http_code}\n' $URL/internal/admin/login/    # 404
curl -s -o /dev/null -w '%{http_code}\n' https://mail-<name>.46.225.191.61.sslip.io/   # 401
```

Then the address the API takes you for. Open the dashboard, and on the server:

```bash
docker logs --since 2m "$(docker ps -qf name=^api-)" 2>&1 | grep request_started | grep dashboard | tail -3
```

`"ip"` must be your own public address. A private one (`10.`, `172.`, `192.168.`) means a
proxy in front lost it, and then every visitor shares one count of failed logins: see
[When it goes wrong](#when-it-goes-wrong). (`"ip": null` on other lines is a request that did
not come through Caddy: the container's own healthcheck, and the web server's own calls.)

Last, from your laptop with the tunnel open, the script that plays several visitors. It needs
Python 3 and nothing else, and locks out nobody real:

```bash
python3 infra/edge_check.py http://localhost:8089
```

It ends with `all ... checks passed`: the admin refused for every forwarded request, the paths
Caddy and Django would read differently refused, the security headers on a page, an API
answer and a refusal, one visitor's ten failed logins locking that address out and no other,
five failures at one login locking that login for every address, under every name the stack
answers to, and no other login, and https detected, by Django and for the web app's pages.
Its logins belong to no account and
its addresses to nobody. CI's `e2e` job runs the same script.

A member who is locked out waits: a minute for an address, five for an account. A password
reset opens the account at once. Restarting the `api` container clears every count.

## Redeploys, logs and passwords

- **Redeploy.** A push to `main` deploys. Coolify does not wait for CI: push what is green.
  **Redeploy** in Coolify does the same by hand, and is what applies a changed variable. Each
  deployment stops the stack, so expect a minute without it; `migrate` runs each time.
- **Logs.** Coolify, the application, **Logs**, one container at a time. Or on the server:
  `docker logs -f "$(docker ps -qf name=^api-)"`. They are JSON, one event a line, and carry
  no transcript text, no query string and no mail address (ADR-0015).
- **A shell.** `docker exec -it "$(docker ps -qf name=^api-)" sh`, or Coolify's **Terminal**.
  The names are `<service>-<application id>-<time>`.

### Passwords

The database's roles get their passwords when the volume is made, and from the role script
after that. `migrate` failing with `password authentication failed` means the variables and
the volume disagree: the first deployment ran before the variables were set, or you changed
them. With the variables as you want them and the `db` container running under them (the
failed deployment leaves it so):

```bash
docker exec "$(docker ps -qf name=^db-)" psql -v ON_ERROR_STOP=1 --no-psqlrc \
  -v owner_createdb=off -U intentguard -d intentguard -f /etc/intentguard/postgres/roles.sql
```

Then redeploy. `COMPOSE_DJANGO_SECRET_KEY` and `MAILPIT_UI_AUTH` need only a redeploy; a new
secret key signs everyone out.

## Phase 2: Cloudflare's tunnel and the domain

The tunnel replaces 80 and 443 as the way in. Do the steps in this order: the client's address
is taken from Cloudflare's header only after nothing but Cloudflare can send it.

There are two places a route can point, and both work:

| | (a) Straight to the stack | (b) Through Traefik |
|---|---|---|
| Routes | `intentguard.<domain>` to `http://localhost:8088`, `mail.<domain>` to `http://localhost:8025` | `*.<domain>` to `http://localhost:80` |
| Path | Cloudflare, cloudflared, Caddy, api | Cloudflare, cloudflared, Traefik, Caddy, api |
| Coolify domains | none for these names | both, as https, with the redirect off |
| What Caddy is told | Cloudflare's headers as sent: `CF-Connecting-IP`, `X-Forwarded-For` ending in the visitor, `X-Forwarded-Proto: https` | Traefik trusts no peer, drops the tunnel's `X-Forwarded-*` and writes its own: `X-Forwarded-For` is a bridge address and `X-Forwarded-Proto` says `http`. Cloudflare's `CF-Connecting-IP` and `CF-Visitor` pass through |
| Before step 6 | Everything already right | The site answers, but all visitors share one count of failed logins and Django takes the request for http (no `Strict-Transport-Security`) |

(a) is the shorter path, and how the owner's other projects are set up. (b) needs no route
per application.

1. **cloudflared.** In Cloudflare, **Networking**, **Tunnels**, create a tunnel, choose
   Docker, and copy the token (it starts with `eyJ`) out of the command shown. In Coolify,
   **+ New**, **Cloudflared**, on this server; put the token in its environment variables and
   deploy. It runs with host networking, as its own resource: the token is never among
   IntentGuard's variables, which every container of the stack would hold.
2. **Routes.** On the tunnel, **Routes**, **Add route**, **Published Application**:
   - (a) `intentguard.<domain>` with service `http://localhost:8088`, and `mail.<domain>` with
     `http://localhost:8025`;
   - (b) `*.<domain>` with service `http://localhost:80`.

   If `localhost` picks IPv6 and the route answers 502, write `127.0.0.1`: the ports are
   published on the IPv4 loopback. Leave the route's **HTTP Host Header** empty: the stack
   must be asked for by its public name (the API refuses any other, and the admin's fence
   reads the name).
3. **The application.** Set `PUBLIC_URL=https://intentguard.<domain>`. Then:
   - (a) remove the two sslip.io domains under **Domains** (Traefik then routes nothing to the
     stack);
   - (b) replace them with `https://intentguard.<domain>:80` for `caddy` and
     `https://mail.<domain>:8025` for `mailpit`, and set **Redirect HTTP to HTTPS** to
     **Disabled**: the tunnel speaks http to Traefik, and the redirect would loop.

   Redeploy.
4. **Verify**, as in [Check the edge](#check-the-edge) with the new names: the health check
   200, the admin 404, the mail UI 401 without its password, and a sign-in in the browser.
   With (b), `Strict-Transport-Security` is still missing here; it comes with step 6.
5. **Close 80 and 443.** In `infra/terraform/hetzner/test/main.tf`, delete the two `rule`
   blocks of `hcloud_firewall.server` whose `port` is `"80"` and `"443"`, and keep the one for
   `"22"`; the comment above the resource then reads "SSH from anywhere", no longer "SSH, HTTP
   and HTTPS". Then `just tf-plan` (it must show the firewall changed in place, two rules
   fewer, and nothing replaced) and `just tf-apply`. From outside,
   `curl -m 5 https://46.225.191.61/` now times out, and the site still answers at its name.
   SSH stays as it is: keys only, with fail2ban.
6. **Tell Caddy that Cloudflare names the client.** Set `TRUSTED_EDGE=cloudflare` and
   redeploy. It is the one variable: Caddy then reads the visitor's address from
   `CF-Connecting-IP` and the scheme from `CF-Visitor`, for the admin's fence and for the
   `X-Real-IP` it hands the API. Nothing changes in the API. Then verify:
   - `curl -sI https://intentguard.<domain>/api/v1/health | grep -i strict-transport-security`
     prints the header;
   - the API's `request_started` lines show your own address as `"ip"`;
   - from the laptop, with the SSH tunnel open:
     `python3 infra/edge_check.py http://localhost:8089 --edge cloudflare` for (b), with
     `--route direct` added for (a). It ends with `all ... checks passed`: failed logins
     counted per `CF-Connecting-IP`, the admin still refused for every forwarded request and
     still there through the tunnel;
   - by hand, if you like: ten wrong passwords in a minute from the laptop, at made-up
     logins, refuse the eleventh attempt there, and a phone on mobile data signs in
     meanwhile. (Five at your own account would lock it for the phone too, for five minutes.)

Never set `TRUSTED_EDGE=cloudflare` while 80 or 443 is open. Through Traefik anyone can send
`CF-Connecting-IP`, and would choose whose failed logins theirs are counted as.

To go back: open the ports again (restore the two rules), set `TRUSTED_EDGE=proxy`, restore
the domains and the redirect, redeploy.

## When it goes wrong

| What you see | Why | Do |
|---|---|---|
| Every page of the API answers 400 | `PUBLIC_URL` is not the name in the browser | Set it to the domain, without a path; redeploy |
| `migrate` or `api` exits with a validation error that names `frontend_url` | `PUBLIC_URL` is not an address (Coolify created it holding the Compose file's placeholder) | Set it to the `https://` address; redeploy |
| Sign-in answers 403 | The request reached the API without `X-Real-IP`: it did not come through Caddy | Reach the stack through its domain or the tunnel to Caddy's port, never the `api` container's own port |
| `"ip"` in the API's log is a private address for a visitor from outside | A proxy in front lost the address. Phase 1: an IPv6 visitor, when Docker forwards IPv6 through its userland proxy (Coolify makes its proxy network with IPv6 when it can, and leaves an existing one alone). Phase 2, route (b): `TRUSTED_EDGE` is still `proxy` | Phase 1: `docker network inspect coolify --format '{{.EnableIPv6}}'` (the proxy's network, `coolify` unless the destination was renamed); if `false`, either accept that IPv6 visitors share one count (an sslip.io name resolves to IPv4 only) or go to phase 2. Phase 2: step 6. The admin stays closed in both cases |
| The admin answers 404 through the tunnel | The address bar has another name than `localhost` or `127.0.0.1`; or the browser or a tool added a forwarding header; or `ADMIN_ALLOWED_CIDRS` lost `private_ranges` | Use the SSH tunnel to Caddy's port with a plain browser at `http://localhost:8089`; put `private_ranges` back |
| The admin signs you out at once | Safari on `http://localhost` | Chrome or Firefox |
| A deployment is killed while building | Memory: both builds at once on top of the running stack | **Stop** the application, then **Deploy**; or set `WORKER_WARM_SCORERS=baseline` |
| A deployment fails with no space left | The disk | **Docker Cleanup**, **Run cleanup**, with volumes kept |
| `/ready` answers 503 with `role=...` | ADR-0038, `docs/runbooks/database-roles.md` | As there |
