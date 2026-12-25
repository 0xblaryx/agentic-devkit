# Electron Conduct

Apply these rules to Electron shells and desktop clients. Inspect Electron, builder/updater versions, main entry, preload, renderer origin, session partitions, and packaging config before editing. The renderer may be a remote web app; do not assume it is trusted local HTML.

## Routing

- Main/preload/renderer flow, IPC, URLs, permissions, or credentials → [security.md](./security.md).
- Application/renderer boundaries, state graphs, feature specifications, visual checks, or performance → [architecture.md](./architecture.md).
- Types/errors, config/dependencies/CLI, or telemetry → the risk-matched [typed JavaScript](../../core/conduct/typed-javascript.md), [runtime configuration](../../core/conduct/runtime-configuration.md), or [logging/observability](../../core/conduct/logging-observability.md) rules.
- Window/app lifecycle, builds, update feeds, signing, or test code → [testing.md](./testing.md).
- Web renderer UI → the enabled frontend/Next.js/React conduct for that renderer.

## Boundaries

- Keep privileged OS and filesystem operations in main, expose minimal typed capabilities through preload, and keep renderer code within browser privileges.
- Keep window/session/update state in the existing main-process modules. Preserve app identity, userData paths, persistent partitions, and single-instance/deep-link behavior when changing startup.
- Keep `contextIsolation: true`, `nodeIntegration: false`, and renderer sandboxing enabled, especially for remote content. Prefer a supported Electron release; treat upgrades as a separately scoped dependency change.

## Fast-review checklist

For local fast reviews (`devkit-review` fast mode): trace changed behavior through startup/deep-link entry, windows and session partitions, preload bridge, validated IPC, privileged operations, and renderer outcome. Prioritize broken behavior, missing authorization, unsafe state changes, duplicate side effects, and main/preload/renderer boundary regressions; trace affected callers/consumers, check UI state/accessibility on changed renderer contracts, keep browser and packaged verification surfaces distinct, and finish with `risk-probe-gate.md` as an internal final pass.

Sources: [Electron process model](https://www.electronjs.org/docs/latest/tutorial/process-model), [security checklist](https://www.electronjs.org/docs/latest/tutorial/security).
