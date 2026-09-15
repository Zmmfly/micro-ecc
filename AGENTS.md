# Git Contribution Guidelines

## Scope

- Apply these rules to commits created in this repository.
- Keep changes focused and preserve unrelated work already present in the workspace.
- Use a `dev/` prefix for new development branches unless explicitly instructed otherwise.
- Do not create commits or push changes without the user's authorization.

## Commit Message Format

### Language and Subject

- Write the entire commit message in English, including the subject, body, and footers.
- Use the following subject format:

  ```text
  <type>(<scope>)[!]: <imperative summary>
  ```

- Use a relevant type: `fix`, `feat`, `refactor`, `test`, `docs`, `build`, `ci`, or `chore`.
- Use a short scope such as `crypto`, `tests`, `build`, or `workflow`.
- Keep the subject within 72 characters and omit a trailing period.
- Describe the actual change; avoid vague subjects such as "update" or "fix bugs".
- Add `!` for breaking behavior and include a `BREAKING CHANGE:` footer explaining migration impact.

### Structured Markdown Body

- Separate the subject and body with a blank line.
- Use Markdown headings and concise bullet points.
- Include all four sections below. State "Not run" or "None" with a reason when appropriate; do not omit important limitations.

  ```markdown
  ## Summary

  - Explain the problem or purpose of this commit.

  ## Changes

  - Describe the significant implementation, test, and documentation changes.

  ## Validation

  - List checks actually executed and their observed results.
  - Identify checks not run and relevant environment limitations.

  ## Compatibility and Security

  - Explain externally observable behavior changes and migration requirements.
  - Identify remaining risks; do not claim guarantees that were not established.

  BREAKING CHANGE: Describe the incompatible behavior and required action.
  ```

- Omit the `BREAKING CHANGE:` footer and subject `!` when there is no breaking change.
- Do not include credentials, private infrastructure details, unrelated local paths, or invented attribution.

## Commit Boundaries and Staging

- Prefer one coherent change per commit.
- Keep implementation changes together with the regression tests and documentation needed to understand and validate them.
- Separate unrelated changes, including repository workflow documentation, into distinct commits.
- Inspect `git status`, the working-tree diff, and any existing staged changes before staging.
- Stage explicit paths or selected hunks rather than blindly using `git add .`.
- Review `git diff --cached` and run `git diff --cached --check` before committing.
- Never include build products, temporary diagnostics, caches, or unrelated user changes.

## Validation Requirements

- Run validation in proportion to the change and record results accurately.
- For ordinary code changes, build affected targets and run their tests.
- For ECC arithmetic, serialization, or signing changes, include regression coverage and independent-reference checks where feasible.
- Check relevant word sizes, byte orders, single-curve configurations, and sanitizers for portability-sensitive changes.
- A compiler-only check is not a runtime test. Host word-size tests are not MCU hardware validation.
- Passing functional tests or sanitizers does not establish constant-time execution or resistance to side-channel attacks.
- Do not describe fixed point-operation scheduling as an end-to-end constant-time guarantee.

## Identity and History Safety

- Use an author identity explicitly approved by the user; ask if none is available.
- Prefer per-command `git -c user.name=... -c user.email=... commit` when an identity is supplied only for a commit.
- Do not alter global Git configuration without authorization.
- Do not amend commits, rewrite history, force-push, or discard work unless explicitly requested.
- A request to commit does not authorize a push.

## Completion Report

- Verify the commit succeeded and inspect the resulting author and subject.
- Report each new commit hash and its purpose.
- Report the current branch, remaining working-tree changes, and whether anything was pushed.
