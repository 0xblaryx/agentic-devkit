---
name: devkit-docker-infra
description: >-
  bootstrap, harden, or audit a project's Docker / docker-compose deployment infrastructure (Dockerfiles, compose,
  deploy/rollback scripts, healthchecks; Laravel and Node.js). Use ONLY when creating, hardening, or auditing
  container/deploy setup. Do NOT use for routine releases, promoting/deploying a commit or branch, routine env-value
  changes or container reloads on an existing pipeline, or verifying a rollout.
disable-model-invocation: true
---

# Docker Infrastructure — Setup & Audit

> Paths like `plugins/<plugin>/conduct/…` resolve under the devkit clone root (`~/.local/share/agentic-devkit` — this skill's symlink target), not the project root.

This skill covers Docker/Compose deployment infrastructure (`setup`, `audit`, `harden`) — not routine application
releases, promoting/deploying a commit or branch, routine env-value changes or container reloads on an existing
pipeline, or verifying a rollout.
Use `devkit-migrate` for moving live production between prepared hosts/providers: storage, DB, then traffic cutover.
Use this skill for infrastructure setup, hardening or deployment audits needed by that move.

Use [`plugins/core/conduct/docker-deployment.md`](../../conduct/docker-deployment.md) as the source of truth. Load it
progressively by section; do not read the 1,000-line document wholesale.

Default to one app node per environment; prod and test may use the same host or separate hosts. Use the multi-node appendix only when one environment actually has multiple app nodes behind a load balancer.
This workflow targets server deployments. Preserve the user's Herd/DBngin local setup; a deployment audit does not
authorize replacing it with local Docker services.
Apply `plugins/core/conduct/git-commit-workflow.md` §6 before any authorized deployment action; setup/audit alone
does not authorize dispatching or cancelling a release.

## Mode

State one mode before proceeding:

- `setup` — scaffold a missing or stub deployment.
- `audit` — report findings without changing files.
- `harden` — apply prioritized fixes to an existing deployment.

If the mode is unclear, ask once.

## Grounding

1. Inspect the existing surface that is relevant and present:
   - `Dockerfile*`, `docker/`, compose files;
   - deploy scripts, `Makefile`, deployment workflows;
   - `docker/INFRASTRUCTURE.md` or `INFRASTRUCTURE.md`;
   - backup scheduling/configuration and environment examples.
2. Determine the topology of each environment: prod + test on one host, separate single-node hosts, or a real multi-node fleet.
3. Map the release path before proposing changes: build host, required tests and promotion, registry or bundle
   transport, immutable service image identities, source/config revision, migration role, runtime roles, and current/
   previous release state. Distinguish Compose-owned stateful services from shared or managed dependencies.
4. Read conduct §13 for Laravel or §13A for a Node.js API + web stack. For another shape, derive a checklist from its project contract and the applicable stack-neutral sections below. Open only source sections needed by observed files or risks:

| Concern | Conduct section |
|---|---|
| Image build, artifact identity/transport, runtime users, build resources | §1 (apply only matching stack guidance) |
| Volumes and asset shadowing | §2 |
| Shared logs and rotation | §3 |
| Ports, external networks, IMDS | §4 |
| Environment and secret distribution | §5 |
| Health, readiness, external dependency preflight | §6 |
| Deploy entry point, migrations, release state, rollback/cutover | §7 |
| TLS termination | §8 |
| Restarts, limits, read-only filesystems, docker.sock | §9 |
| Backup and restore | §10 |
| Operator documentation | §11 |
| Known anti-patterns | §12 |
| Multi-node-only mechanics | §14 |

Resolve material ambiguity through `plugins/core/conduct/clarification-protocol.md` in one concise round.

## Build-host verification

Prefer CI or a dedicated builder. When a serving host also runs `docker build` or `buildx build`, verify memory,
swap, disk and builder-cache headroom live per §1.8. Empty swap on a memory-oversubscribed build host is critical.
If authorized host access is unavailable, report that check as unverified; do not infer capacity from repository
configuration or change the host during an audit. A documented fallback builder must preserve tests and artifact identity.

## Setup

Work one conduct section at a time so only the current rules stay in context. Generate in dependency order. For Laravel, use the sequence below. For a Node.js API + web stack, use §13A: define the runtime image and build, database migration job when needed, API/worker/web services, healthchecks and secrets, deploy/rollback flow, and operator documentation. Do not scaffold PHP/FPM, Artisan, or Laravel queue commands for Node.js.

1. PHP/FPM configuration and nginx configuration.
2. Entrypoint role dispatcher.
3. Backend image and optional frontend image (§1).
4. Compose services, leaf volumes, shared logs, healthchecks, port bindings, restart policy, and log caps (§§2–6, 9).
5. The deploy entry point, tested immutable release, migrations, health gates, rollback and release-state contract
   (§1.9, §7.1–§7.4). Preserve an existing coherent contract instead of replacing it with sample names.
6. Documented operator commands, using the §7.5 baseline or the project's coherent equivalents.
7. Thin deployment/build wrappers around the chosen entry point (§7.6–§7.7); preserve equivalent release orchestration.
8. `docker/INFRASTRUCTURE.md` (§11).
9. Host bootstrap checklist: operator/deploy accounts, directories, environment file, TLS proxy, DNS, registry secrets,
   first image build, and test deploy.

Track these groups as tasks when the environment supports task tracking. Verify each generated layer before starting the
next.

## Audit

1. Walk conduct §13 for Laravel or §13A for Node.js API + web and mark each applicable item `✅ ok`, `⚠️ partial`, or `❌ missing`. For another stack, use its project contract and applicable stack-neutral conduct. Never score a stack-specific item against a different runtime.
2. Before reporting a partial/missing item, read its source section from the table above.
3. Every finding includes file:line evidence, failure mode, conduct section, and severity (`critical`, `important`,
   `nit`).
4. For Laravel, pay special attention to:
   - deploy logic duplicated outside the deploy script (§7.1);
   - missing canonical operator commands or forbidden `docker compose restart` (§7.5, §7.8);
   - `public/build` or parent-directory volume shadowing (§§1.4, 2);
   - compose substitution running without sourced credentials (§5.2);
   - fragmented logs (§3);
   - build-on-serving hosts without swap (§1.8).
5. For Node.js, also check build/release artifact compatibility, migration ordering and role, worker readiness, and rollback across schema versions (§13A).
6. For every stack, trace one release from required tests through promotion/transport, migration, runtime cutover,
   external smoke checks and success markers. Verify immutable images belong to the intended source/config revision;
   a mutable tag, green CI job or healthy container alone does not establish the serving release.
   Keep last-successful state separate from a failed/in-progress attempt and runtime observations after failed cutover.
7. Group findings by severity, then conduct section. Use
   `plugins/core/conduct/review-findings-format.md` and end with at most three highest-leverage actions.

## Harden

Run the audit first, then fix in this order:

1. Data-loss and security gaps.
2. Mount safety and asset shadowing.
3. Environment handling and deploy-script correctness.
4. Operator commands and workflow gaps.
5. Observability and TLS robustness.
6. Cosmetic issues.

For production-affecting operations, provide the exact sequence and obtain confirmation before running it. Update
`docker/INFRASTRUCTURE.md` after every meaningful operational change.

## Verification and reporting

- Use `devkit-verify` for relevant shell, YAML, Dockerfile, and project checks.
- End with 3–6 summary bullets, one highest-leverage next step, and explicitly deferred gaps.
- Cite conduct section numbers and focus the report on findings rather than restating the conduct checklist.

## Boundaries

- Recommend §14 fleet machinery only when the project uses multiple nodes.
- Use candidate/blue-green cutover only when ingress and the project contract support it; keep the previous route
  recoverable until candidate health and external smoke checks pass (§7.9).
- Respect a coherent non-canonical deployment instead of rewriting it solely to match the default.
- Never run destructive Docker operations such as volume removal or `docker compose down -v` without explicit
  per-command confirmation.
- Propose reusable missing rules for `docker-deployment.md`, and keep one-off policy specific to its project.
