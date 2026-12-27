# Site and Product Copy

Shared policy for visitor-facing website and product copy (marketing/landing pages, editorial pages, transactional UI
microcopy, conversational and voice product replies, labels, empty states, errors, and CTAs) in English, Russian, or
the active product locale. Internal technical writing belongs to [communication-style.md](./communication-style.md).
Unrelated internal docs or emails stay out of scope unless they are part of the site or product surface.

## Grounding and provenance

Apply [inputs-grounding-gate.md](./inputs-grounding-gate.md) before drafting or editing copy:

1. Read available, relevant brand/voice guidance, `DESIGN.md`, product glossaries, and neighboring live strings or
   locale files first.
2. Treat voice examples as guidance for diction and rhythm only — never borrow claims, numbers, or terms from them.
3. Trace every consequential claim, metric, SLA, price, testimonial, guarantee, or action outcome to approved product
   facts or explicit requirements. Code proves current implementation (for example, that an export queues work), not
   intended business promises or timing guarantees.
4. Preserve qualifiers, legal notices, and locked reference wording. Flag conflicts between approved requirements and
   live behavior instead of silently smoothing them over.
5. Omit unsupported optional promises. Surface missing material facts or open product questions outside publishable
   text. Reserve explicit placeholders strictly for authorized mockups — never ship `TBD`, `[TODO]`, or invented
   metrics into live copy.

## Functional anti-slop probes

Neuroslop is a reusable formula substituting for a needed fact, decision, action, or expression of identity. Apply
each probe that fits the task scope and available evidence (a single-string edit checks its own promise and context
without hunting for a hero or unrelated sections):

1. **Competitor-swap:** Mentally swap in a competitor's name. If the whole pitch still fits unchanged, look for a
   missing verified detail about this product or audience. Keep familiar task labels (`Save`, «Сохранить») and accurate
   shared benefits; never invent a differentiator.
2. **Cut-the-region:** Remove a heading, paragraph, badge, or section. If no fact, decision, navigation aid, or brand
   cue disappears, delete or merge it. Deliberate repetition is valid when it supports scanning or helps a visitor act
   after reading terms.
3. **Follow-the-promise:** Trace `heading → proof/visual → CTA → real next state` (including pending and failure
   states) across whatever steps are in scope. Verify the visitor can predict cost, commitment, and outcome without
   hidden terms.

## Registers

Match copy to the surface; never apply campaign-page theatrics to routine product controls:

- **Marketing and brand surfaces:** State concrete value, audience, mechanism, and verified proof. Earn persuasion with
  specifics rather than superlatives.
- **Editorial and help surfaces:** Answer the reader's question directly with concrete steps, constraints, and real
  examples.
- **Product and transactional UI:** Prioritize speed of comprehension and accurate expectations. Name the real action
  and consequence (`Download CSV` / «Скачать CSV» for direct download; `Prepare CSV` / «Подготовить CSV» when queued
  with a visible pending state). Give a feasible recovery step on errors and distinguish confirmed failure from an
  unknown outcome. Never botsplain obvious controls.
- **Conversational and voice surfaces (product bots, assistants, spoken skills):** State live status accurately and
  front-load the next valid command or recovery action. Offer only actions currently available in that state, report
  partial or incomplete results honestly, and match diagnostics to the real context instead of reciting irrelevant
  rules. Preserve existing confirmation flows, accepted command aliases, and serialized state/history invariants; never
  add a confirmation prompt or advertised command in copy unless the backing parser and state machine actually
  implement it. When the surface is spoken or TTS-rendered, keep turns brief and easy to parse by ear (roughly three
  options per turn is a useful listening heuristic, not a hard limit), split dense lists into short pages when the flow
  supports pagination (otherwise tighten within platform state/TTS budgets or flag the flow gap), spell opaque codes in
  natural words, and use natural choice conjunctions.

## Language craft and tells (EN and RU)

Investigate these signals; they are prompts to justify or revise, not blanket bans that override brand voice, legal
wording, or valid punctuation. Across every locale, preserve interpolation variables, plural forms, formatting tokens,
and established product terminology:

| Layer | Signals to investigate | Editing move |
|---|---|---|
| Facts and offer | Fictional clients, rounded fake stats (`99.9%`, `10x`, `50,000+`), unsupported scarcity, material terms revealed only after action | Trace claims to approved facts; remove invented proof; state material conditions up front |
| EN prose | Binary contrasts ("not just X, it's Y"), forced triads, throat-clearing ("In today's fast-paced world…"), empty hype (`supercharge`, `unleash`, `unlock`, `elevate`, `seamless`, `game-changer`), false agency, stock profound closers | Name concrete actors, objects, conditions, and user actions; vary sentence length; cut empty preambles |
| RU prose | «Не просто X, а Y», «выведите бизнес на новый уровень», «является эффективным решением», «играет ключевую роль», genitive канцелярит chains, English calques, mixed `ты`/`вы` or drifting object names, scare quotes on plain words | Use local task vocabulary, direct verbs, natural word order, consistent register, grammatical agreement, and locale formats; preserve legitimate Russian dashes (`—`) and avoid English Title Case |
| Transactional copy | `Get started` opening a sales form, «Готово» while a job is still pending, dead-end generic errors, ungrounded limits | Match label to real outcome; state verified constraints only (never invent file limits or timings); provide the next concrete recovery step |
| Conversational & voice | Over-eager assistant persona filler, robotic error-log phrasing, repeated state narration, trailing «чтобы продолжить» boilerplate, unavailable action nudges, raw codes or long unpaged menus in speech | Front-load the next valid command; match diagnostics to live state; cut redundant framing; keep spoken phrasing natural and within TTS/session budgets while preserving aliases and confirmation flows |

## Copy review mode

Local read-only workflow for focused website/product copy reviews (`"review the copy"`, `"проверь текст"`,
`"оцени текст лендинга"`, `"проверь на нейрослоп"`):

1. Establish scope — repo diff, named files/locales, or pasted text/CMS strings (no git diff required) — plus surface
   register, locale, and available ground-truth sources. Note unavailable runtime or missing fact sources explicitly.
2. Run **Grounding and provenance**, the applicable **Functional anti-slop probes**, and **Language craft and tells**.
   Whenever visual assets or imagery are in scope (whether on a frontend site without a running surface or a
   non-frontend site), apply [design-quality.md](../../frontend/conduct/design-quality.md#assets-imagery-and-icons)
   directly without enabling `devkit-css`.
3. Emit findings under [review-findings-format.md](./review-findings-format.md) citing exact phrase or region,
   locale/state, `file:line`, locale key, or quoted excerpt, visitor consequence, and smallest substantiated fix. Report
   unverified layout, live click-through, and breakpoint crops explicitly when no running surface was inspected.
4. Keep the pass local and read-only; run a peer cross-check only when the user explicitly requests one. Block only on
   confirmed misleading irreversible actions, fabricated or contradicted material claims/terms, or broken user recovery.
   Stylistic tells alone are Minor or advisory and never block handoff.

For active patching or rewriting to remove neuroslop, use `devkit-unslop`.

## Provenance

Original policy adapted from ideas in
[Taste Copywriting](https://github.com/Leonxlnx/taste-skill/blob/main/skills/taste-skill/references/writing.md) (MIT),
[Kontur Styleguide](https://guides.kontur.ru/principles/text/styleguide/),
[GOV.UK Error Message](https://design-system.service.gov.uk/components/error-message/),
[Humanizer](https://github.com/blader/humanizer) / [Humanizer RU](https://github.com/ilyautov/humanizer-ru),
[Stop Slop](https://github.com/hardikpandya/stop-slop), and Wikipedia:Signs of AI writing (reviewed Dec 2026). No
upstream runtime, scoring tool, or unconditional word blacklist is included.
