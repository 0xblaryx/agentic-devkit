# Docker Deployment — Conduct

How dockerized projects in this org are built, deployed, and operated.

The **baseline is single-node, two-environment** (prod + test), with the test
env optionally on the same VM as prod. Most projects (Laravel API, optional
Nuxt SSR, mysql, redis) fit this shape.

The multi-node / load-balanced / brand-multiplexed shape is a separate
appendix at the bottom (§14). Apply those rules only when the deployment uses
that shape; a single-node setup uses the simpler baseline.

Skill `devkit-docker-infra` enforces this document when bootstrapping a new
stack or auditing an existing one.

Start from the project's runtime and release contract. PHP/FPM, Artisan,
Laravel paths and the sample Makefile apply to the matching stack only.
Preserve coherent equivalent entry points and topology; apply the release,
data-safety, health and verification obligations below to every stack.
Local development continues to use the user's Herd/DBngin setup.

---

## 1. Image build

### 1.1 Multi-stage builds

Laravel runtime image: three stages — **(a)** `node:*-alpine` builds Vite
assets, **(b)** `composer:2` resolves vendor + dumps optimized autoloader,
**(c)** `php:*-fpm-alpine` runtime copies vendor + built assets in via
`COPY --from=…`. A small fourth stage `FROM nginx:1.27-alpine` copies the
runtime stage's `public/` into itself for the sidecar.

Nuxt SSR image: separate `Dockerfile.frontend` — deps → build (`.output/`)
→ `node:22-alpine` runtime serving on `:3000`.

**Why**: per-stage layer cache; vendor changes don't bust asset cache;
runtime image stays free of node/composer toolchains.

### 1.2 PHP extensions via `mlocati/docker-php-extension-installer`

```dockerfile
ADD --chmod=0755 https://github.com/mlocati/docker-php-extension-installer/releases/latest/download/install-php-extensions /usr/local/bin/
RUN install-php-extensions pdo_mysql gd exif zip intl mbstring bcmath pcntl opcache redis
```

Pulls precompiled extensions when available, falls back to building only for
the rest. Cuts build time by an order of magnitude vs. `docker-php-ext-install`.

### 1.3 Non-root, pin the UID across every stack image

Create a `www` user with `uid=1000` **in every image that touches shared
log/asset volumes**, including the nginx sidecar:

```dockerfile
RUN addgroup -g 1000 -S www && adduser -u 1000 -S www -G www
```

**Why**: the shared `app-logs` volume mounted into nginx + app + worker +
scheduler needs consistent ownership. Default nginx images run as uid 101;
without alignment, nginx-written logs become unreadable to the app's `www`
user (and to log-viewer).

### 1.4 Bake fingerprinted assets into the nginx image — do **not** share
       `public/build/` via a volume

```dockerfile
FROM nginx:1.27-alpine AS nginx
COPY --from=production /var/www/html/public /var/www/html/public
```

A Vite-fingerprinted manifest in the app image must match exactly the files
nginx serves. A named volume mounted at `/var/www/html/public/build/`
freezes on first deploy and shadows fresh image content on every subsequent
deploy (see §2.1) — every release degrades to "manifest references hashed
assets that don't exist". Baking guarantees app + nginx ship as a matched
pair.

**Build-trigger rule (workflow path filter)**: any backend change must
rebuild the nginx image too, because the nginx image `COPY`s the backend
image's `public/`. Backend-only change with a stale nginx image = 404s on
hashed Vite files in production.

### 1.5 Image tagging

- Immutable: `${env}-${sha}` (e.g. `prod-abc1234`). Preserve each tag as the
  rollback target.
- Rolling: `${env}-latest` — a convenience pointer promoted only after the
  built artifact passes required tests. Feature builds do not advance shared
  environment aliases without an explicit project policy.
- Resolve all component images once per release to immutable registry
  digests or verified archive identities (§1.9). Deployment uses those pinned
  references, so queued jobs and same-commit rebuilds cannot mix artifacts.
- Release state records the deployed source/config revision, per-service
  image identities and previous release after all health/activation gates
  pass. `.deploy/*.digest` and `.deploy/compose.env` are baseline paths;
  an atomic release-state file is an equivalent contract. An unchanged
  artifact/config with no forced refresh exits 0 with "nothing to do".

For Laravel + Nuxt + nginx, track backend / frontend / nginx together.
Other stacks declare their actual roles and image set; several roles may
share one image.

### 1.6 Registry namespace must be lowercase, hardcoded

GHCR rejects uppercase in the namespace path. Set
`REGISTRY=ghcr.io/<lowercase-owner>` as a literal workflow value so a mixed-case
GitHub username (e.g. `<github-org>`) cannot enter the namespace. The remote
`bin/deploy.sh` receives `REGISTRY` as an env var, lowercased.

### 1.7 Slim the runtime image

Remove dev-only files **as a final layer in the runtime stage**:
```dockerfile
RUN rm -rf tests/ node_modules/ .git/ docker/ docs/ toolkits/ visual/ \
    .env.example phpunit.xml pint.json eslint.config.js \
    vite.config.ts tsconfig.json components.json \
    resources/js/ resources/css/ storage/logs/*.log
```

Keep `.env` and all secret material out of the image.

### 1.8 Asset-build stage — heap ceiling, memory headroom, where it runs

A non-trivial Vite/webpack bundle exceeds Node's default old-space heap
(~1.5–2 GB). The asset stage must raise it explicitly:

```dockerfile
RUN NODE_OPTIONS="--max-old-space-size=4096" pnpm run build
```

This is a **V8-internal** ceiling for the single build process. If live heap
exceeds it, Node aborts with `JavaScript heap out of memory` *before* the host
ever swaps — so it is **not** interchangeable with host swap (below). Don't
lower it without first confirming the bundle shrank; raising it only helps if
the build is GC-thrashing near the ceiling (measure peak heap first:
`/usr/bin/time -v` → "Maximum resident set size").

**Prefer CI or a dedicated builder** so builds do not compete with serving
traffic. Record builder provenance with the release. A fallback builder is
an explicit infrastructure-outage path; it still runs required tests and
must not turn a code/test failure into a promotable release.

**Where the build runs matters.** If `deploy.sh` builds the image **on the
serving node** (common on single-node test envs), the build's multi-GB heap
lands on top of the running container set. On a memory-**oversubscribed** box
(Σ container `mem_limit` > physical RAM) with **no swap**, the spike drives the
host to zero free RAM → kernel direct-reclaim stall → freeze requiring a manual
reboot (you won't see a clean global OOM line — the box freezes first; the
leading edge is memcg `CONSTRAINT_MEMCG` kills of innocent containers). Two
mitigations, in order:

1. **Provision swap on any build-on-serving node.** Size it to the
   *overcommit gap + build heap* (e.g. ~2 GB structural overcommit + 4 GB build
   heap ≈ 8 GB) — **not** "swap = RAM", a hibernation-era heuristic irrelevant
   to a non-hibernating server. Make it persistent (`/swapfile` in `/etc/fstab`)
   and lower `vm.swappiness` to 10 via `/etc/sysctl.d/`. Swap turns a freeze
   into a slowdown; it does **not** replace the heap flag (different layer).
2. **Move the build off the serving node** when capacity cannot be bounded.
   Before a serving-host build, also verify live free disk, temporary/layer
   space and bounded builder-cache retention, and coordinate its lock with
   deployment. A cache is disposable; release/rollback images are not.

**Trim build peak RSS on test.** On test images, JS/CSS minification buys
nothing (unminified assets are harmless in a test env) but costs CPU and
~0.5 GB peak RSS. Gate it behind a build-arg so prod still minifies:

```dockerfile
ARG DISABLE_MINIFY=0
RUN DISABLE_MINIFY=$DISABLE_MINIFY NODE_OPTIONS="--max-old-space-size=4096" pnpm run build
```
```js
// vite.config.js
minify:    process.env.DISABLE_MINIFY === '1' ? false : 'esbuild',
cssMinify: process.env.DISABLE_MINIFY === '1' ? false : 'lightningcss',
reportCompressedSize: false,   // all envs — gzip-sizing every chunk is wasted CPU/RAM
```

`reportCompressedSize: false` is safe everywhere; the minify flag is a
**memory-headroom** lever, not primarily a speed one. Measure before assuming a
setting speeds the build — most "speed" wins here are actually RAM-headroom.

**Base-image choice is a real (modest) speed lever for the asset stage.** The
build stage is discarded, so its base-image *size* is irrelevant — pick for
build speed. A newer Node major on a **glibc** base beats an older one on
**musl/alpine**: one measured project saw the Vite compile drop ~15%
(`node:20-alpine` 136 s → `node:24-slim` 116 s; `node:22-slim` 121 s), cold
`pnpm install` ~10 s on all three. The win conflates Node version + libc; to
attribute precisely you'd add a `node:24-alpine` run, but the actionable result
is consistent: prefer `node:<latest-LTS>-slim` for the **build** stage (keep the
**runtime** stage alpine for size). Verify the built `manifest.json` / asset
hashes are unchanged after the bump — esbuild/lightningcss are lockfile-pinned,
so only the JS engine differs and output should be byte-identical.

### 1.9 Release artifact contract and transport

Define one release record: source SHA, target environment, per-service image
identities, platform/architecture, builder/run provenance, and the config
revision or safe fingerprint of build-time public settings. Never put secret
values into a release manifest. Keep image-baked public settings consistent
with the target environment; changing runtime env does not rebuild them.

Prefer immutable registry references. When registry access is constrained,
a project may ship a `docker save` bundle with a manifest and checksum.
Before loading it, verify the requested environment, SHA, service set,
architecture, builder evidence and archive checksum. After loading, inspect
the expected image/config or layer identities and labels before activation.
Keep the previous verified artifact available for rollback. Registry,
package-manager cache and application-data storage have separate retention
and recovery responsibilities.

---

## 2. Volumes — mount-safety

### 2.1 Mount **leaf** paths only

The single most important Docker rule on this fleet.

> Named volumes seed from the image on **first creation only**. After that,
> the frozen volume contents shadow whatever the image ships at the same
> path on every subsequent deploy.

Wrong:
```yaml
volumes:
  - app-storage:/var/www/html/storage      # ❌ shadows framework/cache, framework/sessions, …
```

Right:
```yaml
volumes:
  - app-public:/var/www/html/storage/app/public    # ✅ leaf
  - app-private:/var/www/html/storage/app/private  # ✅ leaf
  - app-logs:/var/www/html/storage/logs            # ✅ leaf
```

If you mount the parent, adding a new sibling dir
(`storage/app/exports`, `storage/framework/cache/data`, …) in a later image
build is invisible to the running container — the first-deploy volume wins.
Leaf-mount and the image's `Dockerfile` can `mkdir -p` whatever it needs.

### 2.2 Public-asset shadowing — the same trap, separately

Bake `public/build/` into the nginx image as described in §1.4. Reserve the
`app-public` volume for user uploads, which nginx serves read-only:

```yaml
nginx:
  volumes:
    - app-public:/var/www/html/storage/app/public:ro
    - app-logs:/var/www/html/storage/logs
```
```nginx
location /storage/ {
    alias /var/www/html/storage/app/public/;
}
```
(There is no `public/storage` symlink in the nginx image — `php artisan
storage:link` doesn't reach across containers.)

### 2.3 Named volumes are fragile — back them up off-host

Volumes live in `/var/lib/docker/volumes/`. `docker compose down -v`, disk
failure, or a careless `docker volume prune` deletes them. See §11.

### 2.4 No host bind-mounts to source paths in production

All persistent data in **named volumes**, not `./storage:/var/www/...` bind
mounts. Bind mounts couple containers to host paths and break the image's
ownership/permission contract.

---

## 3. Logging — single discoverable funnel

### 3.1 Funnel every log into `storage/logs/` via a shared volume

Mount the same `app-logs` named volume at `/var/www/html/storage/logs` in
**every** app-stack container (app / worker / scheduler / nginx). Then
configure each component to write there:

- **Laravel**: `storage/logs/laravel.log` (default).
- **PHP**: `php.ini` → `error_log = /var/www/html/storage/logs/php-error.log`.
- **PHP-FPM**: `php-fpm.conf` `[global]` → `error_log = /var/www/html/storage/logs/php-fpm-error.log`.
- **nginx**: `nginx.conf` → `error_log /var/www/html/storage/logs/nginx-error.log warn;`
  + `access_log /var/www/html/storage/logs/nginx-access.log main;`.

**Why**: a single in-app `log-viewer` (laravel/log-viewer or similar) reads
**every** layer's log without operator SSH. Ops keep one path to grep. Logs
survive container recreation (they're on the volume).

This is the reason §1.3 pins uid 1000 across the nginx image — the nginx
worker must write to a directory the app's `www:1000` will also write to,
or log-viewer ends up with permission errors.

### 3.2 Docker json-file rotation — **mandatory**

The default json-file driver is unbounded and will fill the disk. Set
per-service:
```yaml
logging:
  driver: json-file
  options:
    max-size: "50m"
    max-file: "5"
```
or, better, in `/etc/docker/daemon.json` for fleet-wide defaults. Use
smaller caps for chatty stateful services (`max-size: "20m", max-file: "3"`
for redis/mysql).

Independent of §3.1: `storage/logs/*` files are not rotated by Docker. Use
Laravel's daily channel + a logrotate or app-level cleanup if they matter
long-term.

### 3.3 Capture container logs on deploy failure

When a healthcheck fails inside the deploy loop:
```bash
docker logs --tail=120 "$container" \
  > "/var/www/<app>/storage/logs/container/$container.log"
```
The file survives the container's removal and is the first thing on-call
reads.

---

## 4. Networking

### 4.1 Host port bindings on `127.0.0.1` for everything except the host
       reverse proxy

```yaml
nginx:
  ports:
    - "127.0.0.1:${HTTP_PORT:-8080}:80"
mysql:
  ports:
    - "127.0.0.1:3306:3306"  # only if you need SSH-tunnel access
```

Defence-in-depth on top of cloud-firewall security groups. A misconfigured
firewall change must not expose mysql to the internet.

The only listener on `0.0.0.0:{80,443}` is the host's reverse proxy (Caddy
or host nginx — see §9).

### 4.2 Shared external network for cross-tenant infrastructure

When several apps on the same host share an instance of redis/postgres,
create one host-level network and declare it `external: true` in each app's
compose:

```yaml
networks:
  shared:
    name: lemp-shared
    external: true
```

Provisioned once on the host:
```bash
docker network create lemp-shared
docker network connect lemp-shared redis
```

Apps come and go independently of the shared infra.

### 4.3 Pin cross-network env vars in compose, not just `.env`

```yaml
services:
  app:
    environment:
      REDIS_HOST: redis        # pinned, overrides .env
```

A stray `REDIS_HOST=127.0.0.1` in `.env` can't break this — the compose
`environment:` value wins.

Multi-tenant safety: namespace your keys (`REDIS_PREFIX=<app>-database-`,
`<app>-cache-`) because the redis instance may be shared with other apps.

### 4.4 Block container access to cloud IMDS

Cloud metadata services (`169.254.169.254`) can mint short-lived IAM
tokens. **Block containers from reaching these services**, even when the host VM
can:

```bash
iptables -I DOCKER-USER -d 169.254.169.254 -j DROP
```

Track as a systemd unit so it re-applies after reboot. Without this any
tenant container can mint host IAM tokens and exfiltrate cloud resources.

---

## 5. Environment variables

### 5.1 `env_file:` is frozen at container start

`env_file:` injects into the container's environment **once**, at start.
Editing `/var/www/<app>/.env` on the host doesn't reach a running container.
`docker compose restart` does **not** re-read `env_file`. Recreate the
affected services with `make reload-env-test` / `make reload-env-prod` targets
(see §7.5) so operators use the supported reload path.

### 5.2 `env_file:` doesn't populate compose's own substitution scope

This trips up every first deploy. If `compose.yml` substitutes
`${MYSQL_ROOT_PASSWORD}` into a service's `environment:` block, compose
evaluates that against its own **shell env**, not against `env_file:`
values.

A fresh `docker compose up -d` for a stateful service therefore boots
mysql with **empty creds**, initialises the volume with no root password,
and you have to drop the volume and start over.

Fix: the deploy script sources the env file into its own shell **before**
running `compose up` on any stateful service that needs creds in
`environment:`:

```bash
set -a; source "$ENV_FILE"; set +a
docker compose up -d --pull never mysql redis
```

The Makefile's day-to-day compose targets (ps, logs, ad-hoc up --no-deps)
must do the same so substitution resolves the same way:

```make
compose_body = cd $(remote_dir) \
 && set -a && . ./.deploy/compose.env && . ./.env && set +a \
 && docker compose -f $(compose_file)
```

Where `.deploy/compose.env` is a file `bin/deploy.sh` writes after every
deploy with the resolved `BACKEND_IMAGE`/`FRONTEND_IMAGE`/`NGINX_IMAGE` +
`API_HOST`/`FRONTEND_HOST`/`HTTP_PORT`. Both layers source both files →
substitution is reproducible from any operator path.

### 5.3 Keep secrets out of commits

`.gitignore` `.env*` (with `.env.example` checked in as documentation).
Same for `*.json` SA keys, `letsencrypt/.secrets/`, mail API keys. A
pre-commit hook is preferable to discipline.

### 5.4 Secrets distribution

`.env` lives on the host at `/var/www/<app>/.env`, mode `0640`, owned by
the interactive operator account (see §7.1). One-time `scp` by hand on
first provision; subsequent ops use
`make sync-env-test from=.env.test` (or `-prod`).

---

## 6. Healthchecks

### 6.1 Every service has a healthcheck

| Component | Healthcheck |
|---|---|
| PHP-FPM | `cgi-fcgi -bind -connect 127.0.0.1:9000` with `SCRIPT_NAME=/ping SCRIPT_FILENAME=/ping REQUEST_METHOD=GET` against FPM's built-in `ping.path=/ping`. **Requires `apk add fcgi` in the runtime image.** Or a plain TCP probe. |
| nginx sidecar | `wget --spider http://127.0.0.1/healthz` against a Laravel route that returns 200. |
| Queue worker | `pgrep -f 'queue:work'`. Pair with `--max-time=3600` so the worker self-recycles. |
| Scheduler | `pgrep -f 'schedule:work'` (long-running with a stable PID — `withoutOverlapping`/`onOneServer` mutexes still cover safety). |
| MySQL | `mysqladmin ping -h 127.0.0.1` with creds from env. |
| Redis | `redis-cli ping` returns `PONG`. |
| Frontend SSR | `wget --spider http://127.0.0.1:3000/`. |

### 6.2 `start_period`

Always set `start_period`. FPM-based PHP apps need ~90s for the cold-start
artisan caches (`config:cache`, `route:cache`, `view:cache`, `event:cache`).
Frontend SSR needs 15–30s. Without it, the first compose-up flips through
"unhealthy" and trips the deploy-failure path.

### 6.3 Orchestrated startup with `depends_on`

```yaml
depends_on:
  app:
    condition: service_healthy
```

Use `service_healthy` (not `service_started`) for anything that calls into
the dependency at boot. One-shot migrations:
`condition: service_completed_successfully`.

### 6.4 `/up` and `/healthz` routes

Laravel ships `/up` since 11.x. Define `/healthz` as a peer that returns
200 unconditionally (used by the nginx-container healthcheck) and, when
the project has a real readiness contract, `/healthz/ready` that verifies
the dependencies needed to serve traffic. Distinguish liveness from readiness
on single-node deployments too; choose probes from the application contract.
A TCP/DB connection or live worker PID does not prove its processing loop
can progress. State the limits of any weaker probe.

### 6.5 External dependencies and deploy-time smoke checks

For shared or managed services outside Compose, preflight their required
network and a non-mutating authenticated health/read probe before migrations or cutover;
`depends_on` cannot gate them. Record their health and backup owner (§10.5).
After rollout and required data activation/worker refresh, probe each externally
meaningful API/web/admin endpoint through its serving ingress, as well as
container health. Validate/reload proxy
configuration when changed. Explicit media/UDP services need their own port,
firewall and transport checks; an HTTP proxy check cannot certify them.

---

## 7. Deploy script — the single source of truth

### 7.1 One script, called from anywhere

Apply [git-commit-workflow.md §6](./git-commit-workflow.md#6-shared-deployment-destinations) before an authorized
deployment action; serialize peer deliveries by destination even when their source refs differ.

```
.github/workflows/deploy-<env>.yml      Makefile target            Operator SSH
              \                              |                          /
               \                             |                         /
                \____________________________v________________________/
                                  bin/deploy.sh (on the host)
                                              |
                                              v
                                  docker compose up -d …
```

The deploy logic lives in **one file** — `bin/deploy.sh` on the host (or
`bin/gp.sh deploy` for fleets). GitHub Actions wraps it via SSH; the
Makefile wraps it via `gh workflow run` (or via direct SSH as a fallback).
**Same code path, three entry points.**

Keep deploy logic in the host script. The workflow YAML and Makefile remain
**thin wrappers** that pass env vars and call the script.

Deliver the script and Compose/config revision from the exact release being
deployed: install the release files, or sync the host checkout to that commit.
Serialize file delivery with activation and verify the installed revision
before running it. `install -m` establishes ownership/mode; atomic replacement
requires a staged file/release and rename. Do not use whichever revision
happens to be on the host. The SSH fallback verifies the same artifact/config
identities and has all prerequisites needed to use the same entry point.

### 7.2 Two-account model on the host

| Account | Used by | Permissions |
|---|---|---|
| `user` (interactive) | Makefile targets (`reload-env`, `sync-env`, `ps`, `logs`, `shell`, …). | sudo, owns `/var/www/<app>/` (mode `2775`, group `<app>`), in `docker` group. |
| `deploy` (CI-only) | `.github/workflows/deploy-*.yml`. | no sudo, no file ownership, in `docker` and `<app>` groups (group-writable on `/var/www/<app>/`). |

The CI account never needs `sudo` because `2775` on `/var/www/<app>/` lets
the group `<app>` write into it, and the deploy account is in that group.

### 7.3 The script's algorithm

```
1. flock -n /var/lock/<app>-deploy-${DEPLOY_ENV}.lock  → concurrent deploys fail fast
2. Validate the tested release record; pull its pinned images or verify/load
   its bundle, and sync the matching deploy script + Compose/config revision
3. Compare artifact/config identities with the successful release state
   → if unchanged and FORCE_RECREATE unset, exit 0 "nothing to do"
4. Source the protected deployment/app env before Compose substitution (§5.2)
5. Start only Compose-owned dependencies and wait for healthy; preflight
   required external networks/services separately (§6.5)
6. Run a required migration once from the NEW release image with the
   intended migration role; failure aborts before replacing serving apps
7. Recreate the declared API/web/worker or Laravel roles using pinned images;
   a partial rollout requires an explicit compatibility contract
8. Wait for initial role readiness; capture container logs on failure and
   follow the documented recovery path
9. Complete any release-owned data activation and runtime/worker refresh
   required by this stack, then verify final role readiness and external
   smoke checks; failure must not publish success markers
10. Atomically publish current/previous release state and Compose image/env
    references only after all gates succeed
```

Idempotent end-to-end: re-running with no release/config changes exits at step 3.
For Laravel, role refresh may include `php artisan queue:restart`. Node roles
use their own commands, health contracts and least-scope credentials; they
may share an image without sharing a runtime role or migration DB identity.

Keep old and new applications compatible with the migrated schema during
rollout. If release-owned reference/catalog data is outside migrations,
define an ordered, idempotent activation step and its rollback compatibility;
do not introduce blanket production seeding.

Track the deployment attempt and phase separately from the last successful
release. After failed cutover, follow the project's recovery policy and
verify any rollback. If recovery fails or the serving state is uncertain,
retain an operator-visible failed/degraded state with attempted image
identities and observed runtime health. The prior success marker is history,
not proof that the prior release is still serving. Clear the attempt state
only when the resulting serving release has been verified.

### 7.4 Rollback preserves release identity and data safety

Keep the previous successful release record and its verified artifacts.
Use the same deploy entry point to restore that pinned image/config set;
do not move a shared alias or delete state to guess the previous release.
Preserve the project's explicit or automatic rollback contract and exercise
failed-release recovery in an isolated environment, including rollback
against a database already migrated by the newer release.

Image rollback does not reverse schema or reference-data changes. Prefer
expand/contract migrations that preserve compatibility. A down-migration or
data restore requires its own reviewed runbook and explicit approval; never
run it automatically because a container or smoke check failed.

### 7.5 Canonical operator commands

These are the default Laravel baseline commands. Preserve a project's
documented equivalent operator interface and release trigger policy; do not
require PHP/Artisan commands for Node or rename coherent existing targets
solely to match this catalogue. Required operations still need a documented
entry point and consistent environment/credential scope.

#### Deploy (GitHub Actions primary, SSH fallback)

| Make target | What it does | Underlying call |
|---|---|---|
| `make deploy-test` | Trigger `deploy-test.yml`. | `gh workflow run deploy-test.yml` |
| `make deploy-prod` | Trigger `deploy-prod.yml`. | `gh workflow run deploy-prod.yml` |
| `make deploy-force-test` | Same, with `force_recreate=true`. | `gh workflow run deploy-test.yml -f force_recreate=true` |
| `make deploy-force-prod` | Same, with `force_recreate=true`. | `gh workflow run deploy-prod.yml -f force_recreate=true` |
| `make build-images` | Trigger image build. | `gh workflow run build-images.yml` |

The deploy workflows are `workflow_dispatch` only (no auto-deploy on
push), so a merge to `master` doesn't deploy until you explicitly say so.
Optionally: `build-images.yml` auto-triggers `deploy-test.yml` on a
successful `dev`-branch build, so test stays current.

SSH fallback when CI is broken:
```bash
ssh user@<host>
sudo -u <ci-user> DEPLOY_ENV=test REGISTRY=ghcr.io/<owner> \
  API_HOST=api.test.example.com FRONTEND_HOST=test.example.com \
  /var/www/<app>/bin/deploy.sh
```

#### Env / config refresh (no image bump)

| Make target | What it does |
|---|---|
| `make reload-env-test` / `make reload-env-prod` | `compose up -d --force-recreate --no-deps backend worker scheduler` so env_file is re-read (§5.1). |
| `make sync-env-test from=.env.test` / `make sync-env-prod from=.env.prod` | `scp` local env file to the host's `.env`, then `reload-env-<env>`. |
| `make render-compose-test` / `make render-compose-prod` | `cat` the live compose file on the host. |

#### Smoke (local curl, no SSH)

| Make target | What it does |
|---|---|
| `make smoke-test` | `curl -fsS` the frontend and `/up` on the API. Exits non-zero on failure. |
| `make smoke-prod` | Same, against prod hosts. |

#### Inspect / day-to-day (auto-SSH to env host)

Every recipe below comes in a `-test` and a `-prod` variant. The suffix
chooses the host; there is no `env=…` parameter.

| Make target | Equivalent on the host |
|---|---|
| `make ps-test` / `make ps-prod` | `docker compose ps` |
| `make logs-test [service=backend] [tail=100]` / `make logs-prod …` | `docker compose logs -f --tail=$tail $service` |
| `make logs-backend-test` / `make logs-backend-prod` | `… logs -f backend` (shortcut) |
| `make logs-frontend-{test,prod}` / `logs-nginx-{test,prod}` / `logs-worker-{test,prod}` / `logs-scheduler-{test,prod}` | per-service shortcuts |
| `make shell-test` / `make shell-prod` | `docker exec -it <app>-backend bash` |
| `make tinker-test` / `make tinker-prod` | `docker exec -it <app>-backend php artisan tinker` |
| `make artisan-test cmd='about'` / `make artisan-prod cmd='about'` | `docker exec -i <app>-backend php artisan $cmd` |
| `make migrate-test` / `make migrate-prod` | `docker exec -i <app>-backend php artisan migrate --force` |
| `make queue-restart-test` / `make queue-restart-prod` | `docker exec -i <app>-backend php artisan queue:restart` |
| `make db-shell-test` / `make db-shell-prod` | `docker exec -it <app>-mysql mysql -uroot -p"$MYSQL_ROOT_PASSWORD"` |
| `make redis-shell-test` / `make redis-shell-prod` | `docker exec -it <app>-redis redis-cli` |
| `make wait-healthy-test` / `make wait-healthy-prod` | poll `docker inspect --format '{{.State.Health.Status}}'` until healthy or 3 min. |

Conventions:

- **`-test` / `-prod` is always the suffix.** No `env=…` parameter, no
  prefixed or mid-name env tokens. Each env-bound recipe is a separate
  target whose name ends in `-test` or `-prod`. Share implementation
  bodies via a pattern rule or macro, not via a runtime `env` variable.
- The host is resolved per target: `-prod` targets use `APP_PROD_HOST`,
  `-test` targets use `APP_TEST_HOST`. Set `APP_PROD_HOST` etc. in
  `~/.zshrc`, not in the Makefile.
- SSH identity is pinned to a project-specific key
  (`ssh_key ?= $(HOME)/.ssh/<app>_deploy`) so behaviour doesn't depend on
  the user's `ssh-agent` state.
- TTY flags: `-t` for log streaming (line-buffered), `-tt` for
  `shell-*` / `tinker-*` / `db-shell-*` (real TTY).
- The `compose_body` macro sources `.deploy/compose.env` + `.env` so
  ad-hoc compose commands resolve substitution exactly the way `deploy.sh`
  does (§5.2).
- One `pint` / `pint-fix` target (Laravel) for pre-push linting. Cheap
  feedback before CI. Targets that aren't env-bound (`build-images`,
  `pint`, `pint-fix`, `smoke-test`, `smoke-prod`) keep their natural
  names.

### 7.6 Workflow shape — thin SSH orchestrators

The baseline `deploy-test.yml` and `deploy-prod.yml` remain thin orchestrators:

1. Check out the intended release commit; enforce its protected production ref/environment policy.
2. Set up an SSH key from `secrets.DEPLOY_<ENV>_SSH_PRIVATE_KEY`,
   `ssh-keyscan` the host into `known_hosts`.
3. Install matching deploy files with the intended ownership/mode, or sync
   the host checkout to that exact commit; serialize delivery with activation
   and verify the installed revision (§7.1).
4. Pass env vars (`DEPLOY_ENV`, `REGISTRY`, `API_HOST`, `FRONTEND_HOST`,
   `HTTP_PORT`, `FORCE_RECREATE`) plus the pinned release/image identities over SSH and run
   `/var/www/<app>/bin/deploy.sh`.

Required secrets per env:
- `DEPLOY_<ENV>_SSH_PRIVATE_KEY` — SSH key authorised on the box.
- `DEPLOY_<ENV>_SSH_USER` — usually `deploy`.
- `DEPLOY_<ENV>_HOST` — IP or hostname.
- `DEPLOY_<ENV>_API_HOST`, `DEPLOY_<ENV>_FRONTEND_HOST`.
- `DEPLOY_<ENV>_HTTP_PORT` (optional, default 80).
- `DEPLOY_<ENV>_GHCR_USERNAME` / `_GHCR_TOKEN` (optional — fall back to
  `secrets.GITHUB_TOKEN` for public packages).

Other required fields in the workflow:
```yaml
concurrency:
  group: deploy-<env>
  cancel-in-progress: false   # serialise, never cancel a deploy mid-flight

permissions:
  contents: read
  packages: read              # docker login ghcr.io with GITHUB_TOKEN

environment: <env>            # so reviewers + protection rules apply
timeout-minutes: 20           # or 30 for prod
```

Lowercase the registry namespace inside the workflow:
```bash
REGISTRY="ghcr.io/$(printf '%s' "$OWNER_RAW" | tr '[:upper:]' '[:lower:]')"
```

### 7.7 `build-images.yml` shape

Builds the project's declared runtime images; Laravel + Nuxt commonly uses
`<app>-backend`, `<app>-frontend`, `<app>-nginx` in GHCR.

- Use `dorny/paths-filter@v3` to skip rebuilds when nothing image-relevant
  changed (`app/**`, `composer.*`, `resources/**`, `docker/Dockerfile`,
  `docker/php/**` for backend; etc.). `workflow_dispatch.inputs.force_all`
  overrides.
- **Nginx must rebuild whenever backend rebuilds** (§1.4): wire the path
  filter accordingly.
- Publish immutable SHA-tagged images, test the built artifact, then promote
  `${env}-latest` or another environment alias only in a dependent successful
  promotion step. Deployment pins the tested component digests (§1.5).
- Derive `env` from the project's protected release/test refs. Feature-branch
  builds must not advance production or shared test aliases accidentally.
- Record builder provenance and any allowed infrastructure-outage fallback;
  fallback must preserve required tests and release verification (§1.8–§1.9).
- `cache-to: type=registry,mode=max` so every layer is cached across
  runs/branches. **Caveat**: `mode=max` exports all intermediate image
  *layers*, but **not** the contents of `RUN --mount=type=cache` dirs (the
  package-manager store) — that data is builder-local and GC-eligible
  (moby/buildkit #2370). The dependency-**install layer** is still reused via
  layer cache (keyed on the lockfile `COPY`), so a code-only change skips
  install entirely; only a *lockfile change*, or eviction of the store mount,
  forces a re-download. Set `docker buildx prune --reserved-space` high enough
  to keep the store through cleanup; grow the disk when needed. (Cold
  install is often cheap anyway — ~10 s on the project above — so a
  `pnpm fetch`-style restructure to "fix" store caching is usually not worth
  the deploy-path risk.)
- On successful `dev` build, optionally `workflow_dispatch` `deploy-test.yml`
  via `gh api /repos/.../actions/workflows/.../dispatches`. Keeps test
  current without manual ops.
- `concurrency.group: build-images-${{ github.ref }}` + `cancel-in-progress: true`
  — older builds on the same branch are cancelled by a newer commit (the
  newer wins). Deploys are NOT cancelled (they have their own concurrency
  group).

### 7.8 Use deployment targets to reload Compose services

It does not reload `env_file:` (§5.1), it does not pull new images, and it
recreates nothing. Operators reach for it because it sounds right; the
Makefile shape (`reload-env`, `deploy-…`) is the only sanctioned way.

### 7.9 Candidate or blue-green cutover (opt-in)

Use this only when the project has a separate candidate runtime and
switchable ingress. Under the deploy lock, preserve the previous upstream,
start the pinned candidate, and verify its application readiness before
switching routes. Validate proxy configuration, run external smoke checks
after the switch, and restore the previous route on failure before retiring
the old runtime. Keep persistent data and migrations compatible with both
versions. A single-node deployment does not imply zero downtime; record
which topology and recovery path were actually verified.

---

## 8. TLS

### 8.1 Termination on the host, not in the app's nginx sidecar

The sidecar listens on plain HTTP on loopback; the host proxy does TLS,
ACME, HSTS. Cert renewal is then independent of container churn.

### 8.2 Caddy is the default for single-node

Caddy 2 on the host, `:80` (ACME HTTP-01 + redirect) and `:443`. Auto-LE,
auto-renew, certs survive Caddy restarts. Zero cron, zero hooks.

`/etc/caddy/Caddyfile` is **not** shipped by the deploy script — it's
host config. Edit by hand, `sudo systemctl reload caddy`.

Adding a host: add a site block, `dig +short <host>` to confirm the A
record exists, `sudo systemctl reload caddy`. Cert is issued on first
request.

### 8.3 certbot only when Caddy isn't an option

E.g. you need DNS-01 wildcards, or you're behind a fronting nginx config
the team owns. Then host nginx + certbot, `renew_hook = systemctl reload
nginx`. For multi-node cert distribution see §14.

---

## 9. Restart, resource limits, security

### 9.1 `restart: unless-stopped`, always

The default `restart: no` leaves containers down indefinitely after a
crash. `restart: always` restarts even after a deliberate `docker stop`,
which breaks ops. `unless-stopped` is the right answer.

One-shot containers (pre-flight migrate, db seed) use `restart: "no"` +
`condition: service_completed_successfully` on the dependants.

### 9.2 Memory / CPU limits

```yaml
deploy:
  resources:
    limits:
      memory: 1g
      cpus: '1.0'
    reservations:
      memory: 256m
```

For non-Swarm `docker compose`, the equivalent keys are `mem_limit:` /
`cpus:`. Same principle: one runaway container can't consume all host RAM.

MySQL: `innodb_buffer_pool_size ≈ 50–70%` of the limit. PostgreSQL:
`shared_buffers ≈ 25%`. Tune deliberately.

### 9.3 Read-only filesystems where possible

`read_only: true` + explicit `tmpfs:` for writable scratch. Reduces RCE
blast radius.

### 9.4 Pin base image versions

`FROM php:8.4-fpm-alpine`, with versions pinned instead of `latest`. For greater paranoia
pin by digest (`@sha256:…`) and renew deliberately.

### 9.5 Keep docker.sock out of containers

When a container needs Docker API access, constrain it through a proxy with
explicit allowlisted endpoints (e.g. `tecnativa/docker-socket-proxy`) and treat
that proxy as tier-1 attack surface.

---

## 10. Backup & restore

### 10.1 Logical DB backups

`spatie/laravel-backup` (or `pg_dump | gzip`) on a schedule, **gated to
`APP_ENV=production`** so test envs don't paginate S3 with junk:

```php
// routes/console.php
if (app()->environment('production')) {
    Schedule::command('backup:clean')->dailyAt('01:30');
    Schedule::command('backup:run')->dailyAt('02:00');
    Schedule::command('backup:monitor')->dailyAt('07:00');
}
```

Retention: 7d keep-all → 16d daily → 8w weekly → 4m monthly → 2y yearly.
Hard cap (e.g. 5 GB), oldest-first deletion past the cap.

### 10.2 Off-host destination

S3 / Selectel S3 / B2 — anything but `/var/backups/` on the same host. A
disk failure must not be the same incident as a backup loss.

### 10.3 Validate restores

Monthly, restore the latest archive into a throwaway env and verify the
app boots with the expected last-write. An untested backup is not a backup.

### 10.4 Wire failure alerts

`BACKUP_NOTIFICATION_EMAIL` (or equivalent Telegram via a scheduled
`backup:monitor` failing) — a backup that silently breaks 3 weeks ago is
the standard incident.

### 10.5 Shared and managed state ownership

For each stateful dependency, document whether this project, a shared-host
operator or a provider owns its credentials, health, backups, retention,
restore procedure and recovery evidence. Verify that responsibility rather
than adding a duplicate local database/backup service. Application data,
registry artifacts and disposable build caches need separate policies.

---

## 11. INFRASTRUCTURE.md — the operator map

Every project ships `docker/INFRASTRUCTURE.md` covering, at minimum:

1. **Topology** — Mermaid `flowchart LR` of DNS → host proxy → containers
   → datastores.
2. **Source of truth** — table of `bin/deploy.sh`, `docker/compose.yml`,
   `Dockerfile*`, `Makefile`, every workflow YAML, with a one-line role.
3. **Operator paths** — primary (GitHub Actions) vs fallback (direct SSH).
   The fallback **must** be self-sufficient.
4. **Layout** — registry, image tags, hostnames, host paths
   (`/var/www/<app>/{.env,.env.frontend,docker/compose.yml,bin/deploy.sh,.deploy/}`),
   named volumes, ports + bind addresses.
5. **Containers** — table: name, role, healthcheck, restart policy.
6. **Deploy flow** — the §7.3 algorithm, project-specific; builder location,
   required tests/promotion, artifact transport and verification (§1.9).
7. **Rollback** — previous release state, pinned images/config, schema/data
   compatibility and the exercised recovery path (§7.4).
8. **Env-only changes** — `reload-env` recipe with the §5.1 reminder.
9. **TLS** — Caddy config or certbot inventory.
10. **Backups** — ownership per dependency, destination, schedule, retention,
    restore drill and recovery evidence.
11. **Day-to-day commands** — the §7.5 catalogue.
12. **Debug checklist** — 5–10 commands from "is the container up" to
    "is the app's DB reachable from inside the container".
13. **Common failure modes** — symptom → fix recipe, grown over time.
14. **Operational notes** — "never commit X", "image rebuild triggers Y",
    "compose restart does not Z".
15. **Release evidence** — source/config revision, per-service image
    identities, environment/build settings, health/smoke results and when
    current/previous state was committed. Separate image tags from the
    artifact observed serving traffic.

Without this document, only the person who wrote the deploy can operate
it. With it, anyone with SSH can.

---

## 12. Anti-patterns (catalogue)

- ❌ Mounting `/var/www/html/storage` as a single named volume — shadows
  framework/cache subdirs forever (§2.1).
- ❌ Sharing `public/build/` between app and nginx via a volume — stale
  assets vs. fingerprinted manifest (§1.4, §2.2).
- ❌ Backend rebuild without nginx rebuild — same shadowing, via the
  workflow this time (§1.4, §7.7).
- ❌ `docker compose restart` after editing `.env` — env_file is frozen at
  start (§5.1, §7.8).
- ❌ Bare `docker compose up -d mysql` on first deploy when compose
  substitutes creds — mysql initialises with empty root password (§5.2).
- ❌ Putting deploy logic in the workflow YAML or the Makefile recipe — both
  must be thin wrappers around `bin/deploy.sh` (§7.1).
- ❌ Containers reachable to cloud IMDS (`169.254.169.254`) on cloud VMs
  (§4.4).
- ❌ `0.0.0.0:3306:3306` on the host (§4.1).
- ❌ Default json-file driver, no rotation — disk fills (§3.2).
- ❌ `FROM php:latest` — unreproducible (§9.4).
- ❌ Skipping `start_period` — first deploy spuriously "unhealthy" (§6.2).
- ❌ Local-only backups (§10.2).
- ❌ `${{ github.repository_owner }}` in image tags — uppercase breaks GHCR
  (§1.6).
- ❌ Building the asset image **on the serving node** with **no swap** on a
  memory-oversubscribed box — the Vite build's multi-GB heap freezes the host
  (§1.8). Add swap, or build off-box.
- ❌ Lowering `--max-old-space-size` to "save memory", or treating host swap as
  a substitute for it — they're different layers; V8 aborts before swapping
  (§1.8).
- ❌ Relying on `cache-to,mode=max` to preserve a `--mount=type=cache`
  dependency store — it doesn't; the store is builder-local (§7.7).

---

## 13. Quick checklist — Laravel + Nuxt single-node baseline

Use this when bootstrapping or auditing the **standard** Laravel + Nuxt
single-node project. This is the exhaustive mandatory baseline: when a new
single-node MUST rule is added to §§1–11, add its compact check here too.
Each item maps to a source section above.

- [ ] Multi-stage Dockerfile (node → composer → fpm + nginx stage); mlocati
      installer; non-root uid 1000; nginx stage has uid 1000 too. (§1.1–§1.3)
- [ ] `public/build/` baked into the nginx image (not shared via a
      volume); backend changes trigger nginx rebuild in the workflow. (§1.4)
- [ ] Image tags: `${env}-${sha}` immutable + `${env}-latest` rolling;
      aliases promoted only after required artifact tests; deployment pins
      component digests and records current/previous image and config
      identities; registry hardcoded lowercase in workflow. (§1.5, §1.6)
- [ ] Release manifest matches source SHA, environment, service set,
      architecture, builder provenance and build-time public configuration.
      If using an image bundle, verify its checksum/manifest before loading
      and inspect the imported image identities before activation. (§1.9)
- [ ] Runtime image excludes dev-only files and secrets; base images are version-pinned. (§1.7,
      §9.4)
- [ ] Asset stage sets `--max-old-space-size`; if it builds on the serving
      node, that box has persistent swap (sized to overcommit gap + build
      heap), live RAM/disk/cache headroom and coordinated build/deploy locks;
      prefer CI/dedicated builds and retain tests on fallback builders.
      Test builds disable minify via build-arg; `reportCompressedSize:
      false`; build stage uses `node:<LTS>-slim`. (§1.8)
- [ ] Every volume mount is a **leaf** path. (§2.1)
- [ ] nginx mounts public uploaded storage read-only; production has no
      source-code bind mounts. (§2.2, §2.4)
- [ ] `app-logs` shared across app/worker/scheduler/nginx; PHP / PHP-FPM
      / nginx all `error_log` into `storage/logs/`. (§3.1)
- [ ] Per-service `logging:` with `max-size`/`max-file`. (§3.2)
- [ ] Failed deploy healthchecks capture recent container logs under
      `storage/logs/container/`; application file logs have rotation or
      cleanup. (§3.3)
- [ ] Host ports bind `127.0.0.1`; mysql/redis are unreachable on `0.0.0.0`. (§4.1)
- [ ] `REDIS_HOST` pinned in service `environment:` if redis is on a
      shared network, and that host-level network is declared external.
      (§4.2, §4.3)
- [ ] Shared Redis keys are namespaced per application and purpose with
      `REDIS_PREFIX` / cache prefixes such as `<app>-database-` and
      `<app>-cache-`. (§4.3)
- [ ] (Cloud only) IMDS blocked from containers. (§4.4)
- [ ] `env_file:` documented as start-frozen; `reload-env` target exists.
      (§5.1, §7.5)
- [ ] Secret files are gitignored; host `.env` distribution and permissions
      follow §5.3–§5.4.
- [ ] `bin/deploy.sh` sources `$ENV_FILE` before `compose up` on stateful
      services with creds in `environment:`. (§5.2)
- [ ] Healthcheck on every service; `start_period` set; FPM image has
      `apk add fcgi`; `/up` (and `/healthz` if used) wired. (§6)
- [ ] Boot dependencies use `condition: service_healthy`; one-shot migration
      dependencies use `service_completed_successfully`. (§6.3)
- [ ] Required shared/managed dependencies are preflighted separately;
      container readiness and external ingress smoke checks both pass
      before recording a successful release. (§6.4–§6.5)
- [ ] `bin/deploy.sh` is the single source of truth; Makefile + workflows
      are thin wrappers. (§7.1)
- [ ] Two-account host model (`user` for ops, `deploy` for CI). (§7.2)
- [ ] Deploy script: flock, idempotent digest markers, source env, pre-
      flight migrate one-shot, force-recreate flag, post-deploy
      `queue:restart`; any release-owned data activation is idempotent and
      rollback-compatible; success state is published atomically last. (§7.3)
- [ ] Rollback restores the previous pinned image/config set and is tested
      against the migrated database; destructive schema/data reversal has a
      separate approved runbook. (§7.4)
- [ ] Baseline Makefile or documented equivalent operator commands cover
      §7.5 operations (deploy-test/prod,
      reload-env, sync-env, render-compose, smoke-test/prod, ps, logs,
      per-service logs, shell, tinker, artisan, migrate, queue-restart,
      db-shell, redis-shell, wait-healthy).
- [ ] Baseline environment-bound Make targets use `-test` / `-prod` suffixes
      and their matching `APP_TEST_HOST` / `APP_PROD_HOST`; SSH uses the
      project key, interactive/streaming commands use the required TTY
      flags, and `compose_body` sources both deploy and app env files. (§7.5)
- [ ] Workflow shape per §7.6: `workflow_dispatch`, `concurrency.group =
      deploy-<env>` with `cancel-in-progress: false`, `environment: <env>`,
      exact release commit and matching deploy files installed or synced
      under deployment serialization, with their revision verified.
- [ ] Deploy workflows declare `DEPLOY_<ENV>_SSH_PRIVATE_KEY`, `_SSH_USER`,
      `_HOST`, `_API_HOST`, `_FRONTEND_HOST`, optional `_HTTP_PORT`, and
      registry credentials; permissions are `contents: read` and
      `packages: read`; each deploy job has a 20–30 minute timeout. (§7.6)
- [ ] `build-images.yml` uses paths-filter; backend change triggers nginx
      rebuild; immutable build → test → promote ordering; pinned deployment
      identities; registry-mode cache. (§7.7)
- [ ] If candidate/blue-green cutover is used, ingress validation, candidate
      readiness, external smoke and previous-route recovery are exercised
      before retiring the old runtime. (§7.9)
- [ ] TLS terminated on the host (Caddy preferred). (§8)
- [ ] `restart: unless-stopped`; resource limits set; base images pinned;
      no docker.sock exposure. (§9)
- [ ] Read-only filesystems and explicit `tmpfs` are enabled where the
      service permits them. (§9.3)
- [ ] Backups to off-host S3, gated to `APP_ENV=production`, retention +
      cap, restore drill scheduled, and backup failure alerts wired. (§10)
- [ ] Shared/managed state has explicit health, credential, backup and
      restore ownership; registry/cache retention is separate from app data.
      (§10.5)
- [ ] `docker/INFRASTRUCTURE.md` exists and covers all §11 sections.

---

## 13A. Quick checklist — Node.js API + web single-node baseline

Use this for a Node.js API with a web process and optional worker, such as NestJS + Next.js. Start from the project's actual runtime and deployment contract. Sections 1–12 contain Laravel examples; apply only their stack-neutral controls, never PHP/FPM, Composer, Artisan, Laravel queue, Nuxt, or Makefile requirements to a Node.js service.

- [ ] The image uses a pinned supported Node version, installs from the committed lockfile, builds all required workspace packages, and runs the built API/web/worker entrypoints as an unprivileged user. Keep secrets and source-only files out of the runtime where the project's build permits it. (§1, §9)
- [ ] Images have immutable release identifiers. The deploy procedure records the current and previous release and can restore the previous image without relying on a mutable tag. (§1.5–§1.6, §7)
- [ ] CI/dedicated builds are preferred; serving-host builds have live RAM/swap/disk/cache checks and lock coordination. Promotion follows required tests; infrastructure fallback preserves the same gates. (§1.8, §7.7)
- [ ] Source/config revision, environment, component image identities, architecture, builder evidence and build-time public settings match one release. For bundle transport, verify manifest/checksum before loading and inspect imported identities before activation. (§1.9)
- [ ] The database is not publicly exposed. Published API/web ports bind only to the intended interface; the TLS proxy and trusted-origin settings match the application. Secrets come from protected environment or secret files, not images or git. (§4, §5, §8)
- [ ] If migrations exist, they run once with the intended migration role before new API/worker processes serve traffic. Test schema compatibility with both old and new images before claiming rollback works. (§6, §7; active database conduct)
- [ ] API/web/worker roles declare their own commands, config and credentials even when sharing an image. Partial rollout is allowed only with verified artifact/schema compatibility. (§7.3)
- [ ] API, web, database, and worker each have a meaningful health or readiness check with a startup grace period. A worker check proves its processing loop can make progress, not merely that PostgreSQL accepts a connection. Startup dependencies wait for the required health or one-shot completion condition. (§6)
- [ ] Required external services pass preflight; external API/web/admin smoke probes and changed proxy configuration are checked before atomically publishing success state. Media/UDP services have protocol-specific checks. (§6.5, §7.3)
- [ ] Stateful services use restart policies, bounded logs, and measured memory limits. There are no source-code bind mounts or Docker socket mounts in production; persistent mounts are limited to the data each service needs. (§2, §3, §9)
- [ ] Deployment is serialized and fails on an unhealthy release. Rollback, backup, restore, and operator commands are documented and exercised in the project's actual environment. (§7, §10, §11)
- [ ] Rollback restores the previous pinned image/config set against the migrated database; schema/data reversal needs a separate approved runbook. Candidate cutover, when supported, retains a recoverable previous ingress route. (§7.4, §7.9)
- [ ] Compose-owned versus shared/managed state has explicit backup/restore and health ownership. Registry artifacts and disposable package/build caches are not treated as application-data backups. (§10.5)
- [ ] Project-specific database isolation, queue delivery, session/cookie, and external integration requirements are checked against the active stack conduct and project instructions, rather than inferred from the Laravel checklist.

---

## 14. Appendix — multi-node fleet add-on

**Only apply this section if the project really has more than one app
node behind a network load balancer.** For 99% of projects, skip it.

### 14.1 NLB drain/restore around per-node recreate

```
for node in $NODES; do
  nlb drain $node
  ssh $node 'compose up -d --pull always --force-recreate'
  ssh $node 'wait-healthy'
  validate-asset-manifest
  nlb restore $node
done
```

On failure inside the loop, **the drained node stays drained**. Alert
fires. Recovery is explicit (rollback or fix-forward + redeploy).
Provide an env-var override (`PROD_AUTO_RESTORE_ON_FAILURE=true`) for true
emergencies and keep automatic restore disabled by default.

### 14.2 `/healthz/ready` is the NLB target

Laravel-side endpoint that verifies DB + Redis + (Typesense / etc.)
reachability **from the container's vantage point**. A node that loses a
dependency drains itself automatically.

### 14.3 Asset-manifest validation gate

After the new nginx image is up but **before** restoring NLB traffic, walk
every entry in `public/build/manifest.json` and assert each file exists in
the nginx image. Failed assertion → abort, no restore. Catches the
"frontend build dropped a file" class of bug.

### 14.4 Deploy-in-progress marker suppresses the watchdog

Touch `/var/www/<app>/.deploy-in-progress.d/<brand>` at the start of the
per-node loop; remove on exit. The watchdog ignores `unhealthy` events
while the marker exists, so a mid-deploy container restart doesn't fire a
false-positive alert.

### 14.5 Per-node watchdog (systemd timer, 1 min cadence)

Catches `unhealthy` events, restarts the container. Per-key cooldowns:
`FAILURES_BEFORE_ALERT=2` consecutive failures → **one** alert, then
`ALERT_COOLDOWN_SECONDS=1800` silence before the same key can re-alert.
Without cooldowns you get pager storms.

### 14.6 Smoke + drift + prune crons — on a host you control

```cron
*/30 * * * * user gp-cron-alert.sh smoke /var/www/<app>/bin/gp.sh smoke prod
17 6   * * * user gp-cron-alert.sh nlb-drift /var/www/<app>/bin/gp.sh nlb expected
23 4   * * * user gp-cron-alert.sh prod-docker-cleanup /var/www/<app>/bin/server-setup/prod-docker-cleanup.sh
```

Not from a "test box", not from GitHub Actions — both are out of your
control. The prod build node already has registry creds, LB CLI auth, and
env files with Telegram creds; cron is a one-file change. Set `MAILTO=""`.

### 14.7 Multi-node cert distribution (certbot)

One canonical node (A) runs certbot. Other nodes (B, C, …) proxy
`^~ /.well-known/acme-challenge/` back to A so LE validation reaches A
regardless of which node the LB picks. A `renew_hook` + a deploy hook
`/etc/letsencrypt/renewal-hooks/deploy/<app>-distribute` `tar -czhf`s the
new cert and pipes it to a restricted SSH command on each receiver:

```
command="/usr/local/sbin/<app>-cert-receiver-wrap.sh",no-port-forwarding,...
```

with a dedicated ed25519 key + `NOPASSWD` sudo only for the receiver
script. The receiver validates cert/key pubkey match, swaps with
timestamped backups, `nginx -t`, reloads nginx.

**Gotcha**: `certbot certonly` (first-time issuance) does NOT fire
`renewal-hooks/deploy/`. Only `renew` does. After the first issue,
manually fire:
```bash
sudo RENEWED_LINEAGE=/etc/letsencrypt/live/<name> \
  /usr/local/sbin/<app>-cert-distribute.sh
```
Document this loudly in INFRASTRUCTURE.md.

### 14.8 Brand multiplexing (only if you actually need it)

A brand-multiplexed setup runs N brands on the same nodes via per-brand
loopback ports and per-brand compose projects (`docker compose -p <brand>`).
This is a real tax on operator UX (`brand=<brand>` on every command,
per-brand env files, per-brand cert SANs). Use brand multiplexing when the
business requires it; a separate VM per brand is usually simpler.
