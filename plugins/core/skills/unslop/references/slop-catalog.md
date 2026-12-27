# Slop Catalog (Tell → Patch → When to Keep)

Cross-surface patching reference for `devkit-unslop`. Canonical policy lives in the owning conduct docs; use this
catalog for concrete before/after patching moves and keep-conditions. Load only the section(s) matching the target
surface.

---

## §1 Prose, marketing, editorial, and technical text (EN + RU)

Owners: [site-copy.md](../../../conduct/site-copy.md) (visitor-facing) ·
[communication-style.md](../../../conduct/communication-style.md) (internal technical).
Examples below use only supplied facts or explicitly noted verified product premises — never invent capabilities or
numbers to fill a gap left by removed hype.

| Slop tell | Before (slop) | After (patched) | When to keep |
|---|---|---|---|
| Inflated significance, puffery & copula avoidance | "Marking a pivotal moment, our platform serves as a catalyst for clarity and stands as a testament to modern collaboration." *(verified fact: shared draft approvals)* | "Teams approve shared drafts." *(use plain verbs like `shows`, `enables`, `causes` instead of inflating causality)* | Verified historical milestone backed by concrete evidence |
| Negative parallelism / binary contrast | "It's not just a tracker — it's an operating system for growth." / «Это не просто сервис, а экосистема.» *(verified fact: tracks overdue tasks)* | "Tracks overdue tasks." / «Отслеживает просроченные задачи.» | Genuine distinction where the contrast corrects a real misconception |
| Forced rule-of-three & buzzword stacking | "Fast, seamless, and intuitive CSV import — supercharge, unleash, and elevate your workflow." | "Import CSV files." *(add verified details only if grounded)* | Genuine 3-step procedure or 3 distinct verified properties |
| Trailing `-ing` superficial analysis | "We index receipts nightly, thereby ensuring effortless compliance and fostering trust." | "Receipts are indexed nightly." | Participle states an actual technical mechanism or direct cause |
| Throat-clearing, stock openers & profound closers | "In today's fast-paced world, let's dive in… Together, we shape the future." / «Кроме того, стоит отметить…» | Delete preamble and hollow closer; lead with the fact or rule. | Necessary legal or scope qualifier |
| Vague attribution, unbacked proof & fake stats | "Experts agree teams see 10x productivity and 99.9% satisfaction." | Omit confirmed fake/placeholder stats and unsupported optional promotional proof (account for omissions externally as unverified); preserve material terms/SLAs whose source lies outside local scope and flag for owner verification. | Real metric or contractual SLA traceable to an approved source |
| Internal technical boilerplate & filler (PRs/issues) | "Hi team! In order to facilitate a robust architecture, it is important to note this approach works by leveraging retries. Hope this helps!" | Delete greetings/sign-offs, meta-commentary, and corporate-AI swaps (`leverages` → `uses`); preserve exact `file:line`, SHAs, error codes, genuine uncertainty, and actionable suggestions. | Public release notes or user guides (use proper prose per `communication-style.md`) |
| RU канцелярит & English calques | «В целях обеспечения осуществления выгрузки данных в рамках системы…» | «Чтобы выгрузить данные…» | Statutory or contract-locked legal wording |
| Monotonous cadence & EN em-dash spam | Four 18-word sentences each split by `—` for artificial drama. | Vary sentence lengths; use periods, commas, or colons where plain punctuation fits. | Legitimate Russian dashes (`—`) for subject-predicate/apposition, or deliberate editorial emphasis |
| English Title Case in Russian | «Начните Бесплатный Пробный Период Сегодня» | «Начните бесплатный период» | Proper nouns and official product names |

---

## §2 Product microcopy, conversational, bot, and voice/TTS replies

Owner: [site-copy.md](../../../conduct/site-copy.md#registers) (Product & Conversational registers).
Keep copy-only edits within existing parser aliases, state transitions, and pagination support; flag missing behavior
instead of advertising it in strings.

| Slop tell | Before (slop) | After (patched) | When to keep |
|---|---|---|---|
| Over-eager AI persona filler | "Hello there! I'm your friendly AI co-pilot, excited to help you unlock productivity today!" *(verified commands: 'new reminder', 'schedule')* | "Say 'new reminder' or 'schedule'." | First-run onboarding where brief product identity is required once |
| Robotic error-log / manualese | «Недопустимый параметр ввода. Отмена заказа возможна только до передачи в доставку.» | «Отменить заказ можно только до передачи в доставку.» *(add recovery step only if supported)* | External provider error code explicitly required for support escalation |
| End-loaded commands & trailing boilerplate | «Если вы хотите продолжить проверку, чтобы досчитать оставшуюся часть, скажите «продолжить».» | «Скажите «продолжить».» | Condition must precede action because a prerequisite or cost applies first |
| Redundant state narration | «Открываю активный черновик, в котором вы ещё не заполнили поля. Полей пока нет.» | «Черновик пуст.» *(add next valid command if known)* | Explicit state recap requested by the user ("what's the current state?") |
| Unavailable / stale action nudge | Suggesting «пройти дневное задание» when today's task is already finished. | Substitute an alternative only when both parser acceptance and current-state availability are verified; otherwise drop the stale nudge, keep verified status, and flag the gap. | Action is genuinely available or intentionally disabled with explanation |
| Irrelevant rule lecture | Explaining international-transfer limits when a local payment failed for insufficient funds. | State the exact verified cause («Не хватает средств на счёте.») plus only supported recovery actions. | User explicitly asked for the general rule or help topic |
| Dishonest partial/pending status | "No issues found." (when only 20% of records finished scanning) / «Готово» while queued | "Still scanning — no issues found in the first 20%." / «Запрос в очереди.» | Result is complete and confirmed |
| Unpaged spoken menus & raw codes in TTS | Reading 8 options aloud, or speaking raw codes (`ORD-9A2`) and `A, или B, или C`. | Paginate to ~3 options per turn when backing navigation supports pagination (otherwise tighten within budgets or flag the flow gap); speak natural words and `A, B или C`. | Visual screen-only table where scanning 8 rows is fast |
| Unbacked confirmation copy | Adding "Are you sure? Say yes or no." to a string without a pending-action handler. | **Do not fake in copy.** Flag the behavioral gap or add confirmation state + tests in an authorized code change. | Backing state machine already handles the confirmation branch |

---

## §3 HTML structure, semantics, and interactive CTAs

Owners: [design-quality.md](../../../../frontend/conduct/design-quality.md) ·
[site-copy.md](../../../conduct/site-copy.md).

| Slop tell | Before (slop) | After (patched) | When to keep |
|---|---|---|---|
| Infinite card-trap & nested boxes | Every section is 3 identical `rounded-2xl` cards (icon-in-tinted-box + 2-word heading + 2 gray lines), nested in outer cards. | Match layout to content: definition list, comparison table, split prose + real product proof, or direct list separated by whitespace/hairlines. | Truly homogeneous collection of peer items (product catalog or directory) |
| Decorative eyebrow pills, sparkle emoji & fake status dots | `<span class="badge">✨ AI-Powered</span>` or pulsing green "Live" dot above every `<h2>`. | Remove non-status pills, decorative `🚀`/`✨`/`⚡` eyebrows, and fake live indicators; let type hierarchy lead. | Badge or dot reflects real operational status (`Beta`, `Deprecated`, live connection) |
| Twin equal-weight generic CTAs | `[Start Free Trial]` and `[Book a Demo]` side-by-side with identical styling and vague destination. | One primary CTA naming the real next state + a subordinate secondary link only if both paths exist. | Two genuinely primary user intents verified by product flows |
| Glowing "Most Popular" middle tier cliché | Middle pricing card scaled up with neon ring and ungrounded badge. | Clear tier comparison table or subtle neutral emphasis tied to real plan differences. | Verified flagship plan highlighted within existing brand tokens |
| Div-soup, missing semantics & half-wired forms | Clickable `<div onClick>` buttons, skipped heading levels, missing `<main>`/`<nav>`, empty icon button labels, or `<form>` missing plan/coupon inputs. | When markup edits are authorized: use native `<button type="button">` (preserving non-submit behavior inside forms), `<a>`, sequential headings, landmarks, and `aria-label`/`sr-only` text; preserve existing `<form>` attributes and flag missing inputs instead of guessing names. Flag instead of editing when copy-only. | Never keep broken semantics when HTML edits are authorized |
| Unwired controls & dead dashboard widgets | Confirmed-dead `<select onchange="">` filters, static "AI Insight" banners, or placeholder "Tip of the Day" widgets with no backend wiring. | Remove confirmed placeholder widgets and unwired controls when evidence proves no handler/endpoint exists (empty `onchange=""` alone does not rule out delegated JS listeners — verify or flag). | Real wired control or delegated event handler |
| Text baked into images or static SVGs | Localized headline or CTA rendered inside a PNG/SVG banner. | Move editable text into DOM elements over a clean background asset. | Genuine logo wordmark or captured real-product screenshot |

---

## §4 Visual design, CSS/Tailwind, and motion

Owners: [design-quality.md](../../../../frontend/conduct/design-quality.md) ·
[motion.md](../../../../frontend/conduct/motion.md) ·
[tailwind/overview.md](../../../../tailwind/conduct/overview.md) ·
[css/overview.md](../../../../css/conduct/overview.md).

| Slop tell | Before (slop) | After (patched) | When to keep |
|---|---|---|---|
| Default "SaaS glow" palette | Dark background + unmotivated `from-indigo-500 to-purple-600` radial blur blobs behind every hero/CTA. | Remove unmotivated blur blobs; keep verified project semantic tokens when present, or reuse the supplied surface polarity and a restrained legible accent from the existing palette instead of inventing a new theme or bleaching to white. | Approved brand guidelines or intentional surface identity specify that treatment |
| Stacked glass, heavy shadows & extreme radii | `backdrop-blur-xl bg-white/10 border shadow-2xl rounded-3xl` applied uniformly across cards and small controls. | Use one dominant surface treatment per visual job (preserving complementary control borders and focus outlines) with a consistent radius scale matching the design baseline. | Small floating overlay (popover/toast) where translucency aids spatial context |
| Side-tab accent stripe on non-alert cards | Thick colored left border slapped onto every feature/info card. | Reserve left accent stripes for callouts, alerts, or active-selection states. | Semantic callout or status banner pairing stripe with icon/text |
| Monoculture type & micro-typography gimmicks | Unstyled `Inter` at flat weights, random italicized serif accent word mid-heading, orphan/stub lines, arbitrary `text-[14px]` / `p-[13px]`. | Use project type/spacing scale tokens, clear hierarchy, `text-wrap: balance` on headings where supported, and readable line measures (`max-w-prose`). | Established design system uses `Inter` with intentional scale tokens |
| Purposeless / infinite decorative motion | Every section fades up on scroll, ambient floating loops, layout-property transitions (`width`/`height`), no `prefers-reduced-motion`. | Remove motion that fails `motion.md` purpose/frequency gates (only when keyframes/rules are proven local; otherwise propose shared cleanup); follow `motion.md` performance rules, gate hover behind fine pointer, and honor `prefers-reduced-motion`. | High-emotion rare moment or state-continuity transition passing `motion.md` |
| Suppressed focus & universal font overrides | `*:focus { outline: none; }` or `* { font-family: 'Inter', sans-serif; }` overriding monospace/icon fonts. | Restore visible `:focus-visible` indicator and scope base typography to `body` (when global rules have unseen consumers, flag suppressed focus and propose the shared CSS fix instead of deleting global rules blindly). | Global `outline: none` only when paired with a verified visible replacement indicator |

---

## §5 Imagery, SVG, icons, and data visualizations

Owner: [design-quality.md#assets-imagery-and-icons](../../../../frontend/conduct/design-quality.md#assets-imagery-and-icons).

| Slop tell | Before (slop) | After (patched) | When to keep |
|---|---|---|---|
| Fake dashboards, charts, & ornamental KPIs | Hardcoded sparkline, donut chart, or "+340% ROI" widget with invented data presented as product proof. | Replace with real product screenshot/data, remove decorative chart, or label mockup explicitly if authorized wireframe. | Authorized non-production wireframe explicitly labeled as placeholder |
| Malformed LLM inline SVGs | Hand-coded complex illustration SVG with broken geometry, misaligned paths, or clipped detail at display size. | Replace with real asset, crisp icon from the project's icon set, or clean minimal geometric mark verified at rendered size. | Simple verified geometric/brand SVG rendering cleanly across viewports |
| Mixed icon sets & tinted-box icon spam | Thin outline icons mixed with heavy filled glyphs; every subheading preceded by an icon inside a colored rounded square. | Use a verified local icon asset/component only where it resolves (never hand-code icon paths from memory in standalone HTML); drop decorative icons while preserving functional labels and accessible names. | Intentional icon badge pattern defined in approved design tokens |
| Generic glossy 3D / "Corporate Memphis" filler | Floating neon brain/circuit/3D-blob renders adding no explanation or brand mood. | Remove decorative filler or replace with an explicitly briefed visual (subject, framing, token palette, protected crop area, `alt`). | Approved brand illustration style matching real content |

---

## Provenance

Synthesized from local devkit conducts (`site-copy.md`, `communication-style.md`, `design-quality.md`, `motion.md`,
`tailwind`, `css`) and web taxonomy reviewed Dec 2026: Wikipedia:Signs of AI writing, Impeccable, Taste Skill,
Humanizer / Humanizer RU, Stop Slop, Kontur Styleguide, GOV.UK Error Message, and Google/Alexa/Yandex Alice VUI
guidelines. All rules act as contextual investigation and patching triggers, never unconditional aesthetic blacklists.
