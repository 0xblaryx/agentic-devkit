# QA Remark Triage

Verify every open QA remark and QA question (`❓`) against the authoritative specification, task discussion, and codebase contracts before editing code. A QA bullet is an observation to triage, not an automatic requirement.

## Authoritative baseline

Establish the baseline before finalizing any disposition:

1. Task description and acceptance criteria.
2. Linked specifications, plans, design references, and attachments.
3. Later explicit scope decisions and product clarifications in the discussion (these override earlier stale text).
4. Existing codebase contracts and shared platform conventions.

When a QA remark claims missing functionality or altered behavior, check items 1–3. Absence from the baseline does not disqualify a real bug, but it disqualifies unrequested features and invented UX requirements. Treat Step 2 dispositions as provisional whenever spec or codebase-contract evidence is incomplete; confirm them after read-only codebase inspection in Step 3 before editing, and keep an item in `clarify` if governing evidence remains unavailable.

## Dispositions

Classify every open QA remark and QA question (`❓`) before editing. When one bullet mixes a real defect with an unrequested or risky proposed remedy, split them and triage the defect and remedy separately.

| Disposition | Criteria | Action |
|---|---|---|
| `fix` | Violates the baseline (spec, acceptance criteria, or accepted decision), OR is an evidenced functional, security, or data-integrity defect in scope (broken user flow, wrong business/money/permission/state logic, unhandled 5xx/crash/stuck UI, XSS/injection, DB error) **regardless of input realism**, OR is layout/usability breakage under realistic inputs and target viewports. | Reconcile existing fixes or implement with `devkit-coder` and verify locally. |
| `reject` | Out-of-spec QA invention ("fantasy"), cosmetic/layout-only breakage triggered exclusively by synthetic/pathological stress input with no functional/crash/security/data defect, risky or harmful behavior change without product approval, or a request contradicting an explicit spec/decision. | Do not implement. Record spec/risk evidence in the checklist and surface to the operator before shipping the affected rollout or posting. |
| `clarify` | Ambiguous polish, undocumented edge case, or a pure product question (`❓`) with no underlying defect, where neither the baseline nor clear defect/risk criteria settles the outcome. | Do not guess or silently implement. Present the concrete trade-off to the operator alongside any `reject` items. |

## Reject criteria (do not silently implement)

Classify a QA remark (or proposed remedy) as `reject` when it matches any of these patterns:

- **Invented feature / unrequested UX ("QA fantasy"):** QA expects behavior never specified in the task, linked spec, or discussion (for example, demanding heuristic email-domain typo autosuggestion like `gmial.com -> gmail.com` when the spec only specifies email validation or a static reminder).
- **Risky or harmful heuristic:** Implementing the remark introduces data-accuracy, security, delivery, or maintenance risk (for example, guessing or auto-rewriting user email domains, weakening validation/auth guards, or altering shared global components outside task scope).
- **Synthetic / pathological input (cosmetic-only impact):** Visual or layout breakage triggered only by unrealistic adversarial data (such as pasting a 1000-character string with no spaces into a name or title field). **Precedence rule:** explicit spec requirements and evidenced functional, security, or data-integrity failures (5xx/crash, unhandled exception, DB/storage error, XSS/injection, broken submission) always take precedence and stay `fix` regardless of input realism — fix the validation or safety boundary without distorting normal layouts for synthetic strings.
- **Spec contradiction or out-of-scope redesign:** Requests behavior that conflicts with an explicit task/discussion decision, or pulls unrelated screens or global design tokens into a scoped bugfix.

## Right vs. wrong classification

| QA remark | Disposition | Why |
|---|---|---|
| Email field shows a static typo reminder instead of suggesting `gmail.com` for `test@gmial.com` (not in spec) | `reject` | Unrequested feature and risky domain-guessing heuristic that can steer users to wrong addresses. |
| Pasting 1000 unbroken characters without spaces overflows the card layout (no crash/error) | `reject` | Synthetic stress input with cosmetic-only impact; realistic user strings fit. |
| Pasting 1000 characters triggers HTTP 500 or DB truncation error | `fix` | Evidenced backend/data failure regardless of input realism; enforce max length or return a clean validation error. |
| Submission fails on invalid input AND QA asks to auto-correct `gmial.com -> gmail.com` | Split: `fix` + `reject` | Fix the submission failure; reject the unapproved domain-guessing heuristic. |
| Stepper tabs, button labels, or own UI placeholders clip on a 375px mobile viewport | `fix` | Product's own static UI is broken on a realistic target viewport. |
| Realistic short text (for example, a normal sender name) overlaps card artwork at 1280px or mobile | `fix` | Real layout defect under normal user data. |
| Action returned HTTP 502 once and left the submit button stuck loading with no error message (even as sole `❓` item) | `fix` | Real UI error-recovery defect; QA questions are part of the report source and triaged by content. |
| Summary rounds bonuses to whole currency units instead of showing fractional units (spec silent on format) | `clarify` | Undocumented formatting preference; confirm intended rule before changing shared formatting. |

## Operator confirmation and tracker handling

- Implement and locally verify all clear `fix` items immediately — including low-priority/minor `fix` items (low
  severity is never grounds to drop, defer, or split a real `fix` item without explicit operator approval); never let
  a `reject` or `clarify` item stall real defects or unrelated rollout targets.
- Gate only the **affected rollout** (when an undecided `reject` or `clarify` item could change that rollout's contents) and tracker publication: present unconfirmed `reject` and `clarify` items in a compact table (QA remark, disposition, spec/risk evidence) and ask how to proceed:
  - keep declined and explain in the tracker comment that the requirement was not specified and is not considered a bug, with the concrete reason (default for `reject` items);
  - keep declined and omit from the tracker comment;
  - approve as scope expansion (route back through Steps 4–5, then recheck target and reuse any matching active or completed deployment before dispatching); or
  - defer to a separate task or backlog.
- Record disposition and comment-publication permission separately when the operator overrides the default (for example, "skip X, omit from comment"). Skip the pause when zero unconfirmed `reject`/`clarify` items affect the rollout and publication choices are already clear.
- **Tracker comment explanation for declined remarks:** by default for confirmed `reject` items (unless the operator asks to omit them), state concisely and neutrally in the tracker comment that the requested behavior was not in the specification and is not considered a bug, giving the concrete reason (for example, unrequested feature, risky heuristic, or cosmetic-only impact of synthetic input). Never report a declined item as fixed, and never argue or post unconfirmed pushback.
- **All-declined tasks (zero `fix` items):** make no code edits and run no deployment. Present the triage table to the operator; if approved, post a declined-only tracker comment explaining each rejected remark with no fix or deployment claims, or close out as `triage complete, no tracker update` if the operator prefers not to post.
