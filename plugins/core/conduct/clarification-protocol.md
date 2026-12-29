# Clarification Protocol

Shared rule for any skill that needs to resolve ambiguity with the user before producing or writing output.

## When this applies

Apply whenever a skill cannot ground a decision in code, plan, conduct doc, or design source — and the decision affects the output.

## Required steps

1. **Collect all ambiguities first.** Finish reading the inputs, then build the full list before asking questions.
2. **Decide per item:**
    - Keep routine implementation choices and clear defects with obvious corrections agent-driven — proceed without asking.
    - Ask only when further work is genuinely blocked because only the user can resolve a product, UX, architectural, scope, or approval decision, or supply missing facts, authoritative sources, access, or prerequisites unrecoverable through authorized means.
3. **Ask via `AskQuestion` (or the closest available structured interactive input tool) in batches of at most 4** and pause dependent work until the answer arrives (continue only independent work if any). Run follow-up rounds if more are needed. Never present a blocking question as plain-text commentary and continue past it or mark the blocked work complete. An isolated worker or subagent without user-turn access returns its blocking questions to its owner; a top-level harness lacking a structured input tool asks a concise standalone question and stops dependent work until answered.
4. **Each question must include:**
    - what the input currently says (quote or paraphrase),
    - what is unclear or missing,
    - why it blocks the skill's output,
    - the available options when known.
5. **Resolve ambiguities from evidence or user input.** Leave `TBD`, `???`, and placeholders out of the output as resolutions; ask the user when the inputs do not settle a blocking decision.

## Question limits

- Batch at most 4 questions at once; run follow-up rounds when needed.
- Offer concrete options when a small set of choices covers the ambiguity.
- Resume output after the user resolves each blocking ambiguity.

## Explain unexpected behaviour

When the user says "I don't understand", "I expected X but got Y", or challenges an explanation, identify the
expectation and verify the actual code, configuration and runtime state before answering. Explain the gap briefly
with evidence; leave a real defect and a mistaken expectation open until the evidence distinguishes them. Use
`devkit-root-cause` for an unexplained failure. An explanatory question alone does not authorise a fix; continue an
already authorised fix when no material decision or destructive action requires input.

See `plugins/core/skills/plan-reviewer/SKILL.md` (Step 6) for the full pattern.
