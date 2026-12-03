---
description: Run the acceptance gate for a phase and produce a gate report
argument-hint: <phase number, e.g. 1>
---

Run the acceptance gate for **Phase $ARGUMENTS**.

1. Read `docs/phases/phase-$ARGUMENTS-*.md`, section "Cổng nghiệm thu".
2. Run `make check` and report the result.
3. For each gate item, state PASS / FAIL / NEEDS HIỂN (items that require hardware, listening,
   or comparison with REW/Smaart must be marked NEEDS HIỂN with exact instructions for him).
4. Use the `reviewer` subagent to review all changes of this phase (`git log` since the previous
   phase tag) and include its verdict.
5. Write the report to `docs/gates/phase-$ARGUMENTS-gate.md` (create the folder if needed),
   in Vietnamese, with a final line: `KẾT LUẬN: ĐẠT` or `KẾT LUẬN: CHƯA ĐẠT`.
6. Do not tag or merge anything — Hiển decides.
