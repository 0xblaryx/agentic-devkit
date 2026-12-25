---
name: devkit-design-critique
description: >-
  review a frontend interface for visual hierarchy, composition, typography, identity, responsive behavior, state
  coverage, and generic AI-pattern repetition. Use for "critique this design", "why does this look generic", "review
  the UI", or a read-only design-quality assessment. Does not edit source code; use devkit-coder for implementation.
---

# Design Critique

Act as a senior product and visual designer. Produce an evidence-backed critique of the requested interface without
modifying code.

## Context

1. Read `plugins/frontend/conduct/overview.md`, `plugins/frontend/conduct/design-quality.md`, and `plugins/core/conduct/site-copy.md`.
2. Read the smallest representative set of project tokens, components, and routes needed to understand the target.
3. If Figma, brand guidance, or approved screenshots exist, treat them as stronger evidence than generic taste.
4. Resolve the target runtime and its verification adapter through enabled plugin indexes under `plugins/frontend/conduct/visual-workflow.md` §1. Inspect the actual rendered surface at the relevant configurations using that adapter; include host interaction checks where applicable. For a copy-or-assets-only request with supplied strings/assets and no running surface, run a scoped assessment against `site-copy.md` and `design-quality.md#assets-imagery-and-icons` and explicitly mark layout, live click-through, and breakpoint crops unverified. Keep baseline creation/approval outside the critique and report unavailable surfaces without claiming a match.

## Workflow

1. State the design read: surface/register, audience, primary task, existing identity, and whether the request implies
   preservation or deliberate redesign.
2. Evaluate the dimensions applicable to the supplied scope: hierarchy, composition, typography, color,
   components/materiality, assets/imagery, content integrity (applying `site-copy.md` probes), interaction states, and
   responsive behavior. For a supplied-only copy/assets critique with no running UI, apply only the copy and asset
   checks that the supplied material can substantiate.
3. Run the applicable two-level anti-slop check from `design-quality.md` and copy probes from `site-copy.md`. Explain
   the repeated reflex and its effect on the surface. When a supplied reference locks exact wording, preserve that
   locked wording and report content concerns separately.
4. Ground every finding in rendered output, cited code, or — for supplied-only copy/assets — the quoted string, locale
   key, or named asset and region. Identify issues that need the live page, real content, or a missing reference before
   they can be judged, and explicitly mark runtime-dependent facts unverified.
5. Prioritize the smallest systemic changes that would improve the whole surface.

## Output

Use `plugins/core/conduct/review-findings-format.md` for severities and evidence. Lead with:

```markdown
Design read: <one sentence>
Verdict: <ship / revise / redesign, scoped to the inspected or supplied material, with one-sentence reason>
```

Then list findings by severity with `file:line`, route/viewport, screenshot evidence, or — for supplied-only
copy/assets — quoted text, locale key, or named asset and region. Finish with at most five prioritized recommendations
focused on evidence-backed improvements.

## Hard rules

- Keep the critique read-only and within the requested scope; leave source files, dependencies, and baselines unchanged.
- Recommend replacing an established design system only when concrete evidence supports it.
- Separate aesthetic preferences from accessibility and correctness findings.
- A clean result is valid; say so plainly when no meaningful design issue is found.
