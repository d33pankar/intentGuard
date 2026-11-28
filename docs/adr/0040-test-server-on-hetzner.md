# ADR-0040: A test server on Hetzner, made by Terraform and deployed by Coolify Cloud

- Status: accepted
- Date: 2026-11-27

## Context

The product owner wants IntentGuard running where testers and the thesis's readers can reach
it, before any of Phase 5's cloud work is approved. The stack already runs as one Docker
Compose project behind Caddy, and CI tests exactly that.

The owner has a Coolify Cloud subscription. That gives a deploy button, secrets in a UI and TLS,
with the control plane run by Coolify on its side. It needs a server we bring.

The owner chose a CAX11: 2 ARM64 vCPU, 4 GB RAM and a 40 GB disk, in Nuremberg. (A CPX22 in
Falkenstein came first and was replaced the same day.) Measured on the laptop, the stack uses
about 2.5 GB at rest with every scorer loaded, and about 1 GB with the baseline alone.

Coolify deploys a Compose file its own way, read from its source (v4.7.9) and its docs:

- It builds in a helper container and starts the stack from its own directory. The checkout is
  gone by then, so a file mounted from the repository arrives as an empty directory (unless
  "Preserve Repository" is switched on).
- It writes every variable of the application into one `.env` and adds that file to every
  service. Each variable therefore reaches each container, whatever the Compose file gives to
  whom.
- A variable with a default (`${NAME:-value}`) is created holding the default.
- Of a service's own `environment` entries (read at v4.7.6, which the server runs:
  `applicationParser` in `bootstrap/helpers/parsers.php`): a word that is not a reference is
  kept as written and makes no variable; an empty string is replaced by the variable stored
  under that name; an entry with no value is left for Compose, which resolves it from the
  `.env`.
- A service without `restart` gets `unless-stopped`. A service whose `restart` is `"no"` is
  left out of the application's health. `exclude_from_hc` does the same, but Compose itself
  refuses that key.
- YAML anchors and merge keys are resolved by its parser; top-level `x-` keys and `name` are
  dropped.
- Its Traefik trusts no peer's `X-Forwarded-*` headers: it drops them and writes its own.

An open server also shows two gaps of slice 5.4. Behind a proxy every visitor has the proxy's
address, so allauth's limit on failed logins (5 in 5 minutes per address) locked everyone out
together. And `/internal/admin/`, whose login is Django's own form with no limit, answered
anyone.

## Decision

- **One Hetzner Cloud server, `intentguard-test`, made by Terraform** in this repository, under
  `infra/terraform/hetzner/test`:
  - a CAX11 (ARM64) in `nbg1`, at `46.225.191.61`. Coolify builds the images on it, for
    ARM64, as the Apple Silicon laptops do; CI builds x86;
  - Ubuntu 24.04;
  - no Hetzner backups (a test server; `backups = true` adds them at 20% of its price);
  - delete and rebuild protection;
  - a primary IPv4 that outlives the server.

  The monorepo already holds the stack the server runs. The owner's other projects keep their
  infrastructure in separate repositories because each spans several application repositories;
  this one does not.
- **The firewall is Hetzner's.** It admits SSH, 80 and 443 from anywhere, as the owner's other
  servers do. SSH takes keys only and fail2ban bans repeated failures. Limiting SSH to the
  admin's addresses plus Coolify Cloud's published ones was built and dropped, for the same
  rules as the other projects.

  A network firewall also covers Docker's published ports, which `ufw` does not.
- **cloud-init at first boot:**
  - key-only SSH;
  - a 4 GB swap file, for image builds on a 4 GB server;
  - unattended security upgrades;
  - fail2ban for SSH.

  Coolify installs Docker itself.
- **Secrets stay out of Terraform.**
  - The Hetzner token comes from `HCLOUD_TOKEN` (`infra/terraform/.env`, gitignored, loaded by
    the `just tf-*` recipes), never from a variable. It therefore never reaches a tfvars file,
    a plan or the state.
  - The state lives in the owner's existing versioned S3 bucket, with S3-native locking.
- **The SSH key, cloud-init and the image are written once.** `ignore_changes` keeps a later edit
  from replacing the server.
- **`just tf-plan` writes the plan that `just tf-apply` applies.** `terraform.yml` formats and
  validates with no credentials whenever the folder changes. `ci.yml` skips a push that touches
  nothing else.

### The deployment

- **One Compose file.** Coolify deploys `infra/compose.yaml`, the file a laptop and CI run
  (Base Directory `/infra`). Every setting that differs on the server is a variable whose
  default is the laptop's value. `PUBLIC_URL` is the one address the browser uses: the
  frontend URL and the CSRF origin are it, and the API adds its host to the allowed hosts.
  What only a laptop runs is an overlay (`compose.e2e.yaml`, `compose.localstack.yaml`,
  `compose.observability.yaml`; Grafana was a profile, and Coolify would have pulled its 2.5 GB
  image for a service it never starts).
- **Files inside images.** The Caddyfile, the role scripts and a start-up check for Mailpit
  are built into `intentguard-caddy`, `intentguard-postgres` and `intentguard-mailpit`. No
  switch in Coolify has to be right for the stack to find its files. The API image is built
  once, by `migrate`, and the api and the workers run it under one name.
- **`migrate` says `restart: "no"`.** That is Compose's default, and what Coolify needs said.
- **Nothing listens beyond the loopback.** Caddy, Mailpit and Postgres are published on
  `127.0.0.1` (`BIND_ADDRESS`), on a laptop too. Traefik reaches Caddy over the stack's
  network; an SSH tunnel and cloudflared reach the published ports.
- **A public deployment refuses the dev-only defaults.** Coolify fills each variable in with
  the Compose file's default, so a forgotten secret would be the one in the repository. When
  `PUBLIC_URL` names a host that is not this machine, production settings stop the process
  unless the address is https, cookies are Secure, the secret key and the role's database
  password are the deployment's own, and the client's header is named. The message names the
  variables, never a value. Mailpit does not start without a password for its web UI
  (`MAILPIT_UI_AUTH`), and the api waits for a healthy Mailpit: its mails are invitations and
  password resets, and whoever reads them takes any account.
- **The database's superuser has no password.** The image needs one to initialise a volume:
  its entrypoint makes a random one that is told to nobody, and the init script takes it away
  first, before anything that can stop it, while the server still listens on the socket
  alone. A first start that stops half way (the role script refuses a password, the
  container is stopped) therefore leaves no superuser anyone can be over the network; the
  image never initialises that volume again. Since Coolify hands every variable to every
  container, a superuser's password among them would sit in the api's environment, which
  ADR-0038 exists to prevent. The operator reaches the superuser through the container's
  socket, as every recipe already did. The secrets that must exist are kept from the
  containers that do not use them another way (next).
- **No service holds a secret it does not use** (2026-11-28). Compose ranks a service's
  `environment` above its `env_file`. Every service of `infra/compose.yaml` therefore names
  the five secrets the server sets (`COMPOSE_DJANGO_SECRET_KEY`, `COMPOSE_CREDENTIALS_KEYS`,
  `INTENTGUARD_OWNER_PASSWORD`, `INTENTGUARD_APP_PASSWORD`, `MAILPIT_UI_AUTH`) with the
  placeholder `withheld`, merged from one block (`x-withheld`; Coolify's YAML parser
  resolves merge keys before it walks a service, and a service's own entries win). The
  placeholder is a word because of the two rules above: an empty one would be filled in
  with the secret, a missing one resolved from the `.env`.
  - No process reads one of the five names. A service that uses a secret gets it under the
    name its process reads (`DJANGO_SECRET_KEY`, `DATABASE_URL`, `OWNER_DATABASE_URL`,
    `CREDENTIALS_KEYS`, `MP_UI_AUTH`), which the file builds for that service alone and
    which is never in Coolify's `.env`.
  - `db` is the one exception: `roles.sql` reads the two role passwords under the names the
    server sets them by.
  - The keys that seal provider credentials got a Compose-level name for this,
    `COMPOSE_CREDENTIALS_KEYS`, as the secret key has. Django reads `CREDENTIALS_KEYS` at
    start and stops on a malformed key, so a placeholder under that name would have stopped
    every worker.
  - `infra/withheld_check.py` renders each stack as a laptop runs it and as Coolify does
    (its `.env`, with made-up secrets, as every service's `env_file`) and finds each secret
    only in the services that use it; CI's `docker` job runs it.
- **Caddy names the client, once.** A forwarding header counts only from a peer with a private
  address, which only our own proxies have, and `X-Forwarded-For` is read from the right
  (`trusted_proxies_strict`): the first address that is not a proxy's is the client, and what
  a browser forged sits to its left. Caddy writes the result into `X-Real-IP`, over whatever
  was sent, and the API reads that header alone (`TRUSTED_CLIENT_IP_HEADER`, allauth's
  `ALLAUTH_TRUSTED_CLIENT_IP_HEADER`). A request without it is refused where an address is
  needed, not counted with everyone else's. The request log's `ip` is the same address
  (`core/client.py`); django-structlog's own, which believed the leftmost entry, is off.

  A proxy count (`ALLAUTH_TRUSTED_PROXY_COUNT`) was considered and not used. The stack has
  two ways in with different numbers of proxies: through Traefik there are two, through the
  SSH tunnel one. A count of two answers 500 on the second (allauth raises when the header is
  shorter than the count), and a count that is too high lets the visitor choose the entry
  that is read. Ranges do not depend on the path.
- **`TRUSTED_EDGE` says which header names the client.** `proxy`, the default, is
  `X-Forwarded-For`. `cloudflare` is `CF-Connecting-IP`, and the visitor's scheme from
  `CF-Visitor`: behind the tunnel Traefik's own `X-Forwarded-For` is a bridge address and its
  `X-Forwarded-Proto` says http. Cloudflare's headers are trusted only by that setting, and
  it is set only once 80 and 443 are closed, since until then anyone can send them.
- **The admin is fenced at Caddy.** Everything under `/internal/` except the static files is
  refused, with the 404 an unknown path gets, in three cases:
  1. a request that a proxy passed on for a private address. A proxy that loses the client's
     address makes the client look private: an IPv6 visitor behind Docker's userland proxy,
     the tunnel before `TRUSTED_EDGE` is switched. Any header a proxy adds marks the request,
     not only the one that names the client;
  2. an address outside `ADMIN_ALLOWED_CIDRS` (private ranges by default);
  3. a private client that did not ask for this machine by name (`localhost`, `127.0.0.1`,
     `::1`). What comes from outside asks for the public name, whoever hands it over and
     whatever headers are left on it. cloudflared reaches Caddy's published port from the
     very address an SSH tunnel does, so on that route the first rule alone would rest on
     Cloudflare always adding a header.

  So the admin answers `http://localhost:<port>/internal/admin/` on the machine and through
  an SSH tunnel to Caddy's port, which is how the operator comes, and nothing that came
  through Traefik or Cloudflare. A public address that the operator lists is let in at the
  public name, on the word of the proxy that names it.
- **A path is refused when Caddy and Django would read it differently.** Caddy matches a path
  with its dot segments resolved and passes it on as written; Django routes what was written,
  and the admin takes any text as an object's id. A `.` or `..` segment or a backslash,
  encoded or not, answers 400.
- **The web server passes nothing on to the API.** `rewrites()` in `next.config.ts` exist only
  in `next dev`. In a built server they were a second way to `/internal/` and `/api/`, past
  the fence and the client's address; they led nowhere only because the image is built
  without `API_INTERNAL_URL`.
- **Caddy sets the security headers** (2026-11-28; slice 5.4's, without the content security
  policy). On every answer, written as it goes out and over the upstream's own:
  `X-Content-Type-Options`, `Referrer-Policy`, `Cross-Origin-Opener-Policy` (Django's
  values, which `tests/unit/test_edge_headers.py` holds the Caddyfile to) and
  `Permissions-Policy`; no `Server`, no `X-Powered-By`. Two are not written over:
  - `X-Frame-Options` is set only where the upstream gave none. The admin frames two of its
    own views (Unfold marks them `SAMEORIGIN`), and DENY written over them would empty its
    related-object dialogs.
  - `Strict-Transport-Security` goes on the web app's answers alone, for a visitor who came
    over https on the word of a proxy of ours (`X-Forwarded-Proto` from a peer with a private
    address, which is also what Django reads). Django's own answers keep Django's header, so
    it still shows that Django sees https.

  A request has ten seconds to send its headers and ten minutes in all. Nothing limits
  writing, which would cut a five-minute event stream.
- **Failed logins are limited for the address and for the account** (2026-11-28; slice
  5.4's): ten a minute from one address, five in five minutes at one account
  (`10/m/ip,5/5m/key`), where it was five in five minutes per address and any number of
  addresses could go on guessing at one account. Every limit allauth has is spelled out in
  `ACCOUNT_RATE_LIMITS`, at allauth's own value, and a test compares the two. Two things
  stood between that setting and a limit that holds:
  - allauth keeps an account's count under the site's domain and the login, and without
    the sites framework the domain is the request's `Host` header as the client wrote it.
    Django accepts an allowed name with any port, in any case and with a dot at its end, so
    each spelling was a count of its own and five more guesses at the account.
    `AccountAdapter` makes the key from the login alone.
  - The counts live in the API process's default cache, which drops its least recently
    used entries when full. At Django's 300 entries, two hundred failed logins from other
    addresses pushed an account's count out. It holds 100,000 now.
- **`infra/edge_check.py` proves the edge against a running stack**, from the machine that
  runs it: the fence, the paths, the security headers, failed logins limited for each client
  under every forged header and for each account across addresses, and the scheme. CI's
  `e2e` job runs it, and the operator runs it through the SSH tunnel.

## Consequences

- The test server is not production.
  - AWS remains Phase 5's target, and its Terraform waits for cost approval.
  - There are no backups: Hetzner's are off, and slice 5.3 builds ours.
- With 80 and 443 open to everyone, slice 5.4's gaps applied. Closed above: one login
  lockout shared by everyone behind the proxy, `/internal/admin/` reachable at the proxy, no
  limit per account, no security headers on the web app's pages. Still open: limits on our
  own anonymous endpoints, a content security policy (Django's stays report-only), the
  admin's login behind allauth, the TLS overlay.
- **On Coolify every variable still reaches every container; the secrets no longer do.**
  Until 2026-11-28 every container there, `web`, `caddy` and `mailpit` included, held the
  owner role's password, the runtime role's, the secret key and Mailpit's password, on one
  network with the database, and whoever ran code in any of them was the schema owner, which
  may drop the triggers and policies ADR-0038 and ADR-0039 rest on. Now each holds the
  placeholder under those names (Decision). What remains:
  - The rule covers the five names the Compose file knows. A variable somebody adds in
    Coolify under a name a process reads (`CREDENTIALS_KEYS`, `DJANGO_SECRET_KEY`,
    `DATABASE_URL`, `OWNER_DATABASE_URL`) reaches every container as before. The runbook's
    check lists what each container holds, by name.
  - The `db` container holds both role passwords, and `migrate` the owner's: they use them.
  - Each secret was in every container's environment until the first deployment of this
    change. A container that was compromised before then gave them away: whether to rotate
    them is the operator's call (`docs/runbooks/test-server.md`, Passwords).
  - It rests on Coolify keeping a literal `environment` value as written, read in its source
    at v4.7.6 and replayed with its YAML parser, not on a documented promise. The runbook's
    check on the server is the proof after an upgrade of Coolify.

  `COMPOSE_CREDENTIALS_KEYS` may now be set on the test server: it reaches the api and the
  llm-worker alone. The server still holds demo data only: no backups.
- The fence and the client's address are Caddy's. A container on the stack's own network can
  still ask the `api` container directly, for the admin too, and write `X-Real-IP` itself, as
  it could reach the admin before. Only Caddy and Mailpit are given a route from outside.
- A route to Caddy's published port that is neither of the two written down (a TCP forward,
  another proxy) is the operator's to judge: the fence then rests on the name asked for.
  `ADMIN_ALLOWED_CIDRS` is believed as written; `0.0.0.0/0` opens the admin to every public
  address.
- A new volume's superuser has no password, on a laptop too. A volume made before keeps its
  password; `docs/runbooks/database-roles.md` has the statement that takes it away.
- A laptop's stack no longer answers on the network around it. `BIND_ADDRESS=0.0.0.0` opens it.
- When a proxy in front loses a visitor's address, those visitors share one address's count
  of failed logins, as everyone did before. The admin stays closed to them.
- Anybody can lock an account for five minutes with five wrong passwords, from anywhere:
  the price of a limit per account. A password reset opens it at once.
- A changed Django header setting changes nothing a browser sees until the Caddyfile says
  the same; the test that compares them fails first.
- Mailpit keeps its mails in a temporary store: a redeploy empties it.
- Coolify Cloud holds the server's SSH key, with root. Revoking Coolify's access means
  rotating that one key.
