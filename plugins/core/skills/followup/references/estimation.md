# Estimation Follow-Up

Use this branch only when the user explicitly requests publishing or updating an estimate in the tracker (e.g.,
`"followup estimate"`, `"переоцени задачу"`, `"оцени и обнови задачу"`, including misspellings such as `estimage` and
`reestimage` in a tracker follow-up request, or answering an estimation request in the linked discussion). Plain
read-only `"estimate TASK-123"` requests stay in read-only [devkit-estimate](../../estimate/SKILL.md)
(`plugins/core/skills/estimate/SKILL.md`) with zero tracker writes. Complete the tracker interactions even when the
calculation is performed as a separate part of an authorized follow-up request.

1. **Read the current task.** Apply `followup` Step 1 to resolve the exact task and complete discussion. Read linked
   specifications, attachments, the current estimate field, and later scope decisions. For a comment anchor, read that
   comment in the full discussion. Identify what changed since the latest scoped estimate.
2. **Finish the calculation and draft before writing.** Pass the current scope, earlier estimate, and new evidence to
   [devkit-estimate](../../estimate/SKILL.md) (`plugins/core/skills/estimate/SKILL.md`). Complete its calculation and final checks before publishing. Use its
   paste-ready result for the comment and keep working calculations in the session. Record whether the figure is total
   implementation time or remaining work before selecting the tracker field value.
   Estimation alone requires no implementation, deployment, or remote smoke checks; QA reporting gates apply only to
   claims of completed fixes. Do not use `devkit-comment`'s verified-fix format for an estimation reply.
3. **Publish the result.** Running this workflow for estimation authorizes one estimate comment and an estimate-field
   update on each named task, unless the user requests draft-only, comment-only, or another explicit restriction.
   Discover the tracker's actual estimate field, unit, and total-versus-remaining meaning through tool schemas,
   metadata, and project policy. Select the single figure matching that field and the confirmed scope; do not sum
   mutually exclusive options or put remaining time into a total estimate field. If scope or field semantics leave
   multiple materially different values, ask only about that ambiguity before the affected write. Keep a supported
   comment update independent of an unavailable or ambiguous estimate field and report any incomplete field update.
   Post a concise estimate with its scope and material prerequisites; for re-estimation, explain the change from the
   previous figure. Skip an equivalent comment already posted for the same scope and evidence. Update only the
   estimate field, preserving status, assignees, spent time, and unrelated fields. Honor project mention policy.
4. **Read back both updates.** Verify the saved comment and numeric estimate with its unit against the intended result.
   If a write has an uncertain result, inspect the task before retrying to avoid duplicate comments. Report the task
   link, estimate, and verified comment/field outcome in chat, including any blocker. A chat-only estimate does not
   complete this path unless the user requested draft-only output. Stop here; skip the implementation workflow.
