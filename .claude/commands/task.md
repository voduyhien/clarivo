---
description: Start a task from the current phase with the standard workflow
argument-hint: <task id, e.g. 1.3>
---

Start task **$ARGUMENTS**.

1. Find the task in `docs/phases/` and read it together with `CLAUDE.md` and the ADRs/specs it references.
2. Create a branch `feat/p<phase>-<short-name>` from an up-to-date `main`.
3. Enter Plan mode: restate the goal, list files to create/change, the tests you will write first,
   the acoustic assumptions, and open questions. Wait for approval.
4. After approval: TDD loop (test → fail → implement → `make check`), small Conventional Commits.
5. Finish with a summary: what changed, how it was tested, what remains, and the PR description
   (filled from `.github/pull_request_template.md`). Ask before pushing / creating the PR.
