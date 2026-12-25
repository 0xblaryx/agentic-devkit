---
name: devkit-pixel-build
description: >-
  build or refine UI against Figma/design references, OR run visual-preserving UI refactors, token
  extraction, and restyles (capturing/approving baselines first when absent). Use for both reference-driven
  UI implementation and guarded visual changes across the active runtime.
claudeSubagent: true
---

# Pixel Build — Reference Implementation & Guarded Visual Changes

Pick one explicit mode before editing (never mix their sources of truth):

- **Reference build mode:** Figma, screenshot, or approved design reference is the source of truth.
- **Guarded change mode** (visual-preserving refactor, token extraction, or intentional restyle/adaptive fix): approved existing visual baseline is the source of truth.

1. Resolve target, active plugins, runtime/host, affected surfaces, and project components/tokens. Follow core coding conduct (`devkit-coder` if available) before any edit.
2. Load `plugins/frontend/conduct/visual-workflow.md` for the selected mode and choose actual runtime tools via enabled plugin indexes.
3. **Establish source of truth first:**
   - *Reference build:* extract a measured design ledger (composition/control inventory, boxes, spacing, typography, colors, states, adaptive constraints, icons/assets); resolve missing assets before substitution.
   - *Guarded change:* classify refactor vs intentional restyle, enumerate targets/states/configs, and verify current output against each approved baseline before editing; if baselines are missing, capture and obtain explicit approval first, and resolve missing persistent assertion tooling before claiming regression protection.
4. Reuse primitives; make only requested changes while preserving public contracts and loading/error/empty/blocked/partial/success + accessible interactions.
5. Run the adapter's structural/layout audit and visual comparison/assertions per cell; inspect mismatch output, live measurements, and diff crops; label checks that do not establish design fidelity or persistent regression protection.
6. Iterate with ordered delta triage, focused rechecks, and one complete final pass. Pure refactors must match every configured cell (restore unintended deltas); present intentional deltas for approval before updating only named baselines.
7. Report files, reused/new tokens/components, per-cell evidence, delta resolution, approvals, risks, and unverified surfaces. Never hide defects with broad thresholds, masks, or unapproved baseline replacement.
