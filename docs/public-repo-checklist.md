# Public source review, 2026-12-29

**Needs follow-up.** The supported audience is a single macOS user running from
source. A hosted service and binary distribution are out of scope.

## History and hosting

1. **History and privacy — fixed on branches, follow-up needed for retained copies.**
   All seven branches at review time now use the cleaned history (main `9232bd8`).
   A fresh fetch confirmed removal of the AI notes ref and the original page photo
   from branch history. Commit identities now use GitHub noreply addresses.
   GitHub-managed pull request refs still retain earlier history. Ask GitHub Support
   about removing sensitive references and cached views. Avoid merging old clones.
2. **Rights — follow-up needed.** The real book photograph is local only in the
   proposed checkout. Metadata removal alone does not establish distribution rights.
   Review permissions before redistributing any third-party excerpts or images.
3. **Publication settings — pass for main and private reporting.** GitHub confirmed
   private reporting is enabled. The active branch ruleset requires pull requests
   for main and blocks deletion and force pushes. It requires zero approving reviews.
   Secret scanning and push protection were enabled. No releases, tags, Actions
   artifacts or Pages site were listed. Review tag protections before publishing releases.

## Other checks

- **Files — pass for proposed tree.** The 196 historical source paths include project
  plans, session logs and contributor roles kept for this project's workflow. No tracked
  environment files, data directories or other photos surfaced. The synthetic Kindle
  fixture stays. A new clone skips the optional photo check if its local input is missing.
- **Runtime — pass for local use.** Electron isolates the renderer and blocks foreign
  navigation. The backend binds IPv4 loopback with a per-launch token. Only image and
  event routes accept query tokens. Use trusted documents and a dedicated clone.
- **Outbound data — documentation finding addressed.** README covers Git sync and
  push, configurable Ollama processing, proxies, optional summaries and external review
  scripts. No app telemetry or automatic paid fallback was identified.
- **Dependencies and CI — finding.** npm audit reported zero vulnerabilities.
  uv audit flagged Pillow 13.0.0 (GHSA-rr9w-vmjp-9cg9). No patched version was listed
  and application code does not call ImageMath. Recheck with `uv audit --locked` in
  backend and upgrade when fixed. No Actions workflows ship. The default token is
  read-only and cannot approve PRs.
- **License metadata — pass.** Both manifests now match the repository's Apache-2.0
  license. This does not establish rights to third-party material.

## Coverage

The checkout was complete. The audit covered 125 local commits and a separate fetch
of 15 advertised GitHub refs (seven branches, seven PR heads and AI notes), 179 commits
including all local commits. Gitleaks with redaction scanned Git history and commit
messages, the HEAD export and unrelated pending files separately. No credentials were
detected. There were no tag annotations. Unadvertised refs and independent copies
cannot be assessed from this checkout.

## First run and verification

**Pass for the synthetic desktop flow.** In a temporary HEAD export with the proposed
manifest and fixture changes, a clean environment and cached packages, `uv sync --locked`
and `npm ci` succeeded. The built Electron app processed synthetic Kindle and OCR inputs
against a temporary bare Git remote and cleaned up an abandoned batch. The development
launcher, real user files, live Ollama and authenticated GitHub pushes remain unverified.
Local README links resolved and both external prerequisites returned HTTP 200.

- `scripts/test.sh` passed 637 Python and 274 frontend tests. Three live tests were
  deselected. A separate run confirmed the missing photo skips its live test.
- `scripts/integration.sh` passed 250 tests. `scripts/ui-test.sh` built the app and
  passed three Electron tests. TypeScript passed. Ruff showed the same 13 issues as HEAD.
- Static architecture checks passed. External AI stages of architecture and code review
  were excluded to keep the diff local. The code review script produced a placeholder.
  Manual diff review found no changes to runtime code or dependency versions.
- The original index was empty. The existing modified summary spec and untracked
  contributor instructions and agent roles were scanned separately and excluded
  from the proposed source tree.
