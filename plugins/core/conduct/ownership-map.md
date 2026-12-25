# Rule Ownership Map

This file defines strict ownership for plugin rule families.

## Why

To avoid duplicated or conflicting rules, each policy family has one owner plugin.

## Owners

- `devkit-core`:
  - shared process standards
  - spec/test-case workflow
  - global review/reporting conventions
  - context management and token optimization
  - research-first and verification loop disciplines
  - shared typed-JavaScript, runtime configuration, telemetry, feature-design, and behavioral/test traceability protocols
  - internal technical communication style and visitor-facing site/product copy standards (EN/RU)
- `devkit-laravel`:
  - Laravel and backend architecture conventions
  - FormRequest, Policy/Gate, Eloquent, service/action patterns
- `devkit-frontend`:
  - tool-agnostic frontend architecture
  - shared visual design, assets/imagery craft, and motion decisions; browser visual verification mechanics
  - generic CSS best practices (deduplication, reusable variables/tokens)
- `devkit-inertia`:
  - Inertia transport, page props contracts, and form/navigation behavior
- `devkit-vue`:
  - Vue component, composable, and state organization conventions
- `devkit-tailwind`:
  - Tailwind utility conventions and repeated arbitrary value policy
- `devkit-nuxt`:
  - Nuxt runtime/SSR/data-fetching conventions
- `devkit-nestjs`:
  - Nest modules, dependency injection, controllers, guards, and backend integration rules
- `devkit-express`:
  - Express middleware, router/service boundaries, Node jobs, streams, and backend integration rules
- `devkit-drizzle`:
  - Drizzle schema, SQL, transaction context, and migration safety
- `devkit-react`:
  - Shared React hooks, TanStack Query, Zustand, and account-scoped client state
- `devkit-nextjs`:
  - Next.js App Router, server/client boundaries, rendering, and cache semantics
- `devkit-react-native`:
  - React Native/Expo routing, native lifecycle, NativeWind integration, secure storage, and native builds
- `devkit-electron`:
  - Electron main/preload/renderer privilege boundaries, sessions, packaging, and updates

## Ownership Rules

1. A policy must have one owner only.
2. Non-owner plugins reference the owner policy and keep its full text in the canonical owner document.
3. Conduct docs remain canonical source of truth; skills summarize and enforce them.
