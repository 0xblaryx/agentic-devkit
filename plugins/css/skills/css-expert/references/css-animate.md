# CSS Animate

Implement CSS motion after deciding that motion improves the interaction. This workflow owns CSS technique and
verification; for read-only motion reviews, use [motion.md](../../../../frontend/conduct/motion.md#motion-review-mode)
via `devkit-review`. When `devkit-frontend` is enabled, also apply `plugins/frontend/conduct/motion.md` for shared product and
interaction policy.

Also consult:

- [modern-patterns.md](./modern-patterns.md) for current CSS patterns;
- [browser-compat.md](./browser-compat.md) for support and fallback decisions.

## Workflow

1. Read the triggering interaction and existing motion tokens/components.
2. Name the motion's purpose and reduce its amplitude/duration as interaction frequency increases. When
   `devkit-frontend` is enabled, apply its full motion conduct.
3. Choose the smallest interruptible technique that fits.
4. Implement with visible default content and scoped performance costs.
5. Add reduced-motion and pointer-mode behavior.
6. Exercise repeated triggers, reversals, and supported viewports.

## Technique selection

```text
Simple state change or frequent interaction?
└─ CSS transition

Element entering from a DOM/state change?
└─ Transition + @starting-style when supported

Authored multi-step sequence that will not reverse mid-flight?
└─ @keyframes

Scroll progress or element visibility?
└─ animation-timeline: scroll() / view(), behind @supports

Page or shared-element navigation?
└─ View Transition API

Gesture, velocity, or physics-driven input?
└─ CSS is not sufficient by itself; use the project's existing motion/gesture layer
```

Prefer transitions over keyframes for rapidly reversible UI because transitions retarget from the current value.

## Timing and tokens

Reuse project tokens. When none exist, start from the ranges and curves below, then tune in the rendered interaction.

```css
:root {
  --motion-fast: 160ms;
  --motion-standard: 220ms;
  --motion-ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  --motion-ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);
}
```

Reuse the project's equivalent motion tokens instead of introducing a parallel scale.

## Patterns

### Press and hover feedback

```css
.button {
  transition:
    transform var(--motion-fast) var(--motion-ease-out),
    background-color var(--motion-fast) ease;

  &:active {
    transform: scale(0.97);
  }
}

@media (hover: hover) and (pointer: fine) {
  .button:hover {
    transform: translateY(-1px);
  }
}
```

Keep press feedback subtle and limit its animation to the pressed component; preserve surrounding layout.

### Origin-aware entry

```css
.popover {
  transform-origin: var(--popover-transform-origin, top center);
  opacity: 1;
  transform: scale(1) translateY(0);
  transition:
    opacity var(--motion-fast) var(--motion-ease-out),
    transform var(--motion-fast) var(--motion-ease-out);

  @starting-style {
    opacity: 0;
    transform: scale(0.96) translateY(-0.25rem);
  }
}
```

Use the component library's transform-origin variable when it provides one, and enter from a subtle scale near `1` such as `scale(0.96)`.

### Scroll-linked enhancement

Content must be visible without animation. Add the enhancement only when the browser supports it.

```css
.section {
  opacity: 1;
  transform: none;
}

@supports (animation-timeline: view()) {
  .section {
    animation: section-reveal linear both;
    animation-timeline: view();
    animation-range: entry 10% entry 80%;
  }

  @keyframes section-reveal {
    from {
      opacity: 0.4;
      transform: translateY(1rem);
    }
  }
}
```

Match each reveal to the content and frequency so repeated sections do not receive a mechanical, identical treatment.

### View transitions

```css
@view-transition {
  navigation: auto;
}

.hero-image {
  view-transition-name: hero-image;
}

::view-transition-old(hero-image),
::view-transition-new(hero-image) {
  animation-duration: var(--motion-standard);
  animation-timing-function: var(--motion-ease-in-out);
}
```

Names must be unique in the active document. Confirm the transition does not delay navigation or leave duplicate
elements visible.

## Performance

- Prefer `transform` and `opacity` for continuous motion.
- Animate `transform` and `opacity` frame by frame; reserve layout properties for discrete state changes.
- `clip-path`, color, filter, blur, mask, and shadow are allowed only for bounded effects verified on target browsers.
- List intended properties in each transition instead of using `transition: all`.
- Scope `will-change` to elements with an imminent animation, then remove it when that animation ends.
- Use percentage transforms when movement should follow the element's own size.

## Reduced motion

Prefer component-level alternatives over a global `!important` reset:

```css
@media (prefers-reduced-motion: reduce) {
  .popover,
  .section {
    transform: none;
    animation: none;
    transition-duration: 0.01ms;
  }
}
```

Preserve opacity, color, progress, or instant state feedback when it helps comprehension. Remove parallax, large
position changes, and decorative choreography.

## Verification checklist

- [ ] The animation has a named UX purpose appropriate to its frequency.
- [ ] Existing duration/easing tokens are reused or deliberately extended.
- [ ] Repeated triggers and rapid reversals keep animation state stable without unexpected jumps or restarts.
- [ ] Popovers and menus use the correct spatial origin.
- [ ] Content is visible when animation support or observation fails.
- [ ] Hover motion is gated for fine pointers.
- [ ] Reduced-motion behavior is useful and does not erase essential feedback.
- [ ] No unintended layout animation or `transition: all` remains.
- [ ] The interaction has been feel-checked at realistic speed and, when necessary, in slow motion.

## Provenance

Retains the original css.dev MIT lineage and adapts motion decision ideas from
[Emil Kowalski's skills](https://github.com/emilkowalski/skills/tree/6bf24434f7730ad169077756cf9c7cd7bd675fc6)
(MIT). Framework-specific performance claims are intentionally excluded unless they can be verified in the target
project.
