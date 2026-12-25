# Frontend Conduct

This section contains shared UI architecture, design and motion policy, plus browser-specific CSS and visual verification.

## Scope

- Frontend layering and separation of concerns
- Reuse and abstraction policy
- Data contract stability
- Generic CSS conventions (non-Tailwind)
- Visual design quality and motion decisions

## Boundaries

- Do not include tool-specific rules here (Nuxt, Inertia, Vue internals, Tailwind internals).
- Reference `plugins/core/conduct/ownership-map.md` when in doubt.
- Apply shared design and motion decisions through the active runtime's adapter. CSS/DOM/Playwright mechanics apply to browser renderers only; use the target runtime's layout/accessibility and interaction evidence elsewhere.

## Routing

- Reference implementation, guarded visual changes, or choosing runtime verification tools → [visual-workflow.md](./visual-workflow.md); resolve the surface/host adapter before applying mechanics.
- Visual direction, redesign preservation, hierarchy, assets/imagery, and anti-slop review → [design-quality.md](./design-quality.md).
- Visitor-facing site and product copy (EN/RU grounding and anti-slop) → [site-copy.md](../../core/conduct/site-copy.md).
- Animation purpose, timing, physicality, interruption, and reduced-motion behavior → [motion.md](./motion.md).
- Visual implementation, screenshot comparison, and baseline approval → [visual-implementation.md](./visual-implementation.md).
- Deterministic local visual baselines and Playwright Test diff triage → [playwright-visual-regression.md](./playwright-visual-regression.md).
- Non-browser surfaces and host/window integration → the matching enabled plugin index's visual/interaction verification route.

## Architecture

- Keep rendering concerns in UI layers and business logic in reusable abstractions (composables, services, utils).
- Reuse existing components, composables, and helpers before creating new abstractions.
- Keep data contracts explicit and stable across layers.
- Require clear loading, empty, and error states for every async UI.
- Avoid duplicated logic and duplicated UI patterns when a shared abstraction is appropriate.

## Generic CSS rules (browser renderers)

- Avoid duplicated hardcoded values for repeated styles (especially colors, spacing, radius).
- Move repeated values to reusable CSS variables or design tokens.
- Keep class naming consistent with the project convention (BEM, utility-first, etc.).
- Prefer maintainable, composable styles over one-off overrides.
- If a value repeats in multiple places, extract it rather than copy it.

## Fast-review checklist

For local fast reviews (`devkit-review` fast mode), read risk-matched framework/styling/visual conducts for touched files and prioritize:

1. Behavioral regressions and obvious bugs.
2. Security risks (input handling, auth/session misuse, XSS vectors).
3. Convention breaks per active framework, component, state-management, and styling conduct.
4. UX regressions (loading/empty/error states, navigation, forms, accessibility, and misleading or ungrounded visitor-facing copy/assets per `site-copy.md` and `design-quality.md`).
5. Major duplication or architectural drift, followed by an internal `risk-probe-gate.md` pass.
