# SDD ledger — plan: docs/superpowers/plans/2026-10-08-record-graph-rebuild.md

Execution approved 2026-10-08: implement directly in this session.

Ruling: preserve and edit the existing feature checkout — approved work depends on numerous uncommitted/untracked source files absent from HEAD; a fresh HEAD worktree would omit them. Baseline source archive, manifest and diff are in the session visualization directory under rebuild-baseline. No reset or bulk staging.

Pre-flight: Tasks 1/2/6 share stop/capture synchronization. Use one short recording lock for registry and receipt commits, no nested acquisition; rendering occurs after receipt commit. Tasks 3/4/5 share stable source identifiers. Persist pointers and message IDs, never infer from prose. Tasks 7/9 change public APIs together; remove obsolete registrations only after new endpoints pass.

Ruling: implement storage operations with JSON dictionaries matching the plan contracts and validate at boundaries. Keep modules small; reuse existing WorkStore locking and note parsing. Separate native note graph from retired entity data.

Tasks 1–7: implemented. Persistent opt-in registry; immutable source bytes and receipts; explicit export import; dated conversation projections; sourced topic/decision links; bounded context and lifecycle hooks; shared MCP/CLI service with project-local hook setup.

Task 8: selected pilot cutover complete. 36 legacy records migrated with byte/hash verification; original SQLite and consistent snapshot preserved. Cached old commands route through the registry, and matching installed legacy commands were replaced. Stopped registrations permit only explicit legacy migration. Final legacy fingerprint remained unchanged after cutover. Automatic rollback is intentionally omitted: stop the registration, retain both stores, use preserved code/settings snapshots for manual recovery. Historical unassigned exports are not silently attached to this project; use explicit import for a selected JSON source.

Task 9: public feature removal and instruction cleanup complete. Entity extraction/database APIs, generic note mutations/organization and share/review workflows were retired to review/retired-code as text. The obsolete Antigravity team/harness instructions were archived; current client/workflow docs use the new tools. Existing unrelated user changes were not reset.

Task 10: automated verification and live data/settings cutover complete; real client UI acceptance remains unverified. Native app automation is unavailable in this session. Opening a Codex file panel is not an Obsidian UI test. Fresh/start/resume/input/stop were exercised through separate Python hook processes; actual MCP stdio initialization, discovery and status call passed against a synthetic vault. Actual apps must still demonstrate subsequent events/context and Obsidian graph navigation. External backup/restore verification remains the agreed follow-up scope.

Final independent review: one fresh read-only reviewer found five issues. Fixed legacy stop bypass, quadratic receipt scans, concurrent manual-save loss, partial invalid imports, and incorrect source-date grouping. Added reproductions/regression tests. No second review loop.

Ruling: original timestamps with explicit timezone (or Unix seconds) determine the displayed day; otherwise use original legacy receive time or current receipt receive time. Display uses +09:00; historical Korean offset changes are outside current support. Raw supplied timestamps are always preserved.

Ruling: preserve externally edited note versions by moving the previous file to a recovery snapshot and publishing without overwriting a concurrent new save. A crash between these steps can require restoring the snapshot; document that local recovery path. Generated views remain disposable, manual additions do not.

Ruling: record fields are verbatim event fields, not a claim that embedded client context was separated from human typing. Coverage explicitly labels that uncertainty. No transcript scanning or attachment downloading.

Fresh verification (2026-10-08):
- `python -B -m unittest discover -s tests -q`: **109 tests passed**, 8.138 seconds. Run outside the process-communication sandbox; the isolated MCP test timed out inside it and passed in 0.809 seconds outside.
- `git diff --check`: passed (existing CRLF conversion warnings only).
- New synthetic demo: 3 originals verified byte-for-byte, no orphan blobs, no projection conflicts, sourced decision/topic links and both roles in restored context. Output: session visualization directory `recording-demo-final/report.json`.
- Synthetic benchmark with 200 existing receipts: full input hook (commit + projection + context) **0.998 seconds**, configured timeout 15 seconds; context 7,947 characters. This is a fixture measurement, not a guarantee for arbitrarily large archives.
- Selected live project: `f0a7cb5e-67e5-4667-8f97-d8e279e120c4`, 36 migrated receipts, 8 initially generated views, zero conflicts, Codex/Claude project settings installed, original DB and old settings retained. Added one project decision and three topics linked to four actual user instructions. Shared work changed from synthetic pilot status to current implementation and pending UI checks through WorkStore ownership APIs.
- Reports: `review/recording-cutover.json`, `review/recording-benchmark.json`; reusable synthetic entry point: `examples/recording_demo.py`.
- Final read-only live verification: all 36 receipt/raw pairs valid; all 27 source message targets located; 12 generated graph nodes and 27 generated outgoing edges, zero unresolved generated edges. This verifies file/link structure, not the Obsidian GUI.

No commit, merge, push, all-project activation, external backup or real-app verification was performed.

## Follow-up: actual app verification, 2026-10-08

The next human turn supplied actual Codex hook context (revision a11d352d03e2650e55984ffcfcca7153f5375552f237847f63b838c75249de1c). Verified the preceding real Stop receipt (sequence 37) and current UserPromptSubmit receipt (38) against their raw payloads and generated note. The current chat received automatic context; this does not verify a new chat or app restart.

This turn exposed the separate computer-use node runtime. Obsidian 1.13.7 was inspected directly: project overview → decision → exact user message heading navigation passed, and the native graph displayed the project links under a project path filter. The earlier UI-unavailable note applies only to the earlier execution environment. Hash-based filenames remain a readability issue in the graph; links function correctly.

Current live MCP connection still returns the legacy tool catalog/status shape. Do not mistake the newly installed hook's success for a refreshed MCP connection. Reconnection and actual new-chat/Claude acceptance remain pending. No unrelated chat was created or messaged for testing.

Detailed evidence: `review/recording-live-verification.json`. Separate backup destination was requested from the user and has not been selected or written.

## Follow-up: readable graph and daily layout, 2026-10-08

Approved change applied to the selected project: seven session notes became one daily note, with sessions and stable source anchors retained. Three topic files and one decision now have readable names. Native Obsidian's default `tag:#record-map` graph displays five nodes (overview, three topics, one decision). Verified the decision source opens the exact user instruction in the consolidated daily note. Removed only the empty old date directory.

Original raw files and receipts were not changed. Full pre-migration snapshots and earlier backups remain; total disk usage therefore did not shrink. Future successful generated-note updates retain distinct manual fragments rather than repeated full copies. Full snapshots remain until the views manifest commits, and survive failures for manual recovery. Migrated manual navigation is rewritten while fenced literal examples remain untouched.

Independent review found and reproduced manual-annotation link loss and premature snapshot cleanup; both fixed with regression tests. Also corrected the migration test's UTC/KST date mismatch. Final full suite: **116 tests passed**, 10.419 seconds, with MCP process communication allowed. `git diff --check` passed with line-ending warnings only. Live verification and sizes: `review/daily-layout-verified.json`; initial migration evidence: `review/daily-layout-applied.json`. MCP reconnection, actual new-chat/Claude acceptance, and separate external backup remain pending.

## Follow-up: one project start note, 2026-10-08

The user approved combining brief and overview into `프로젝트.md`. Purpose/scope remain editable before the managed navigation block; generated links update without replacing this introduction or manual notes. New registrations use only the unified note. Unconverted legacy projects remain compatible. WorkStore and context restoration accept the unified note and resolve renamed homes through the stored path/marker.

The selected live project was migrated with raw/receipt and registration hashes unchanged: 49 receipts and 39 message targets verified, 9 visible vault notes, 5 graph nodes, zero missing links. Re-registering and rebuilding did not recreate brief/overview. Original notes and pre-migration view manifest are preserved in records/home-snapshots. Evidence: `review/project-home-applied.json`.

Focused independent review found ownership preflight and renamed-home restoration gaps; both reproduced and fixed with regression tests. Full suite: **121 tests passed**, 9.246 seconds; diff check passed (line-ending warnings only). Current MCP reconnection and actual new-chat/Claude acceptance remain separate pending checks; restored context was verified through the current Python services. No separate backup destination was configured.

## Follow-up: Claude Desktop Code hook launch failure, 2026-10-08

User reported successful manual MCP retrieval but no automatic capture/context in the Claude Desktop Code tab. Target session 07d4b4eb-4c23-4d84-93b0-3e8ad28364c0 (Claude Code 2.1.293) recorded hook_non_blocking_error for SessionStart, UserPromptSubmit and Stop: Git Bash removed unquoted Windows backslashes and could not find Python, exit 127. Only hook diagnostic attachments were used as evidence; no transcript import or synthetic live records were performed.

Reproduced the exact launch failure in a disposable vault. Changed Claude installer to exec form (`command` executable + `args` vector), replacing only owned prior shell hooks. Existing Codex command format remains unchanged. Regression tests execute the installed handlers with synthetic lifecycle/input/answer payloads and confirm saved messages/context, preservation of unrelated hooks and idempotent setup. Full suite: **123 tests passed**, 10.300 seconds.

Applied to this project's .claude/settings.local.json with backup. Actual installed command accepted a non-recording diagnostic event for all three entries; no live receipts were created. Preserved Codex verification and marked Claude actual-session retest pending. Evidence: `review/claude-hook-launch-fixed.json`. User needs to open a fresh Code-tab chat in this project to verify actual input/answer capture and automatic context; do not equate manual MCP reads with automatic hook success.

## Follow-up: actual Claude new-chat acceptance, 2026-10-08

The user supplied the fresh Desktop Code session response. Verified session cd5d7d45-041f-42b1-a055-a004cc9a03e4 against actual receipts 56–58: SessionStart, UserPromptSubmit and Stop. Receipt/raw integrity passed; the 58-character user input and 1,585-character assistant answer exactly match their raw payloads and appear in the daily note with valid source anchors. Session diagnostics confirm automatic Obsidian context on both SessionStart and UserPromptSubmit and successful Stop execution. No synthetic live records or transcript import were used.

Updated only Claude's verification scope and shared work status; retained Codex's existing verification. Evidence: `review/claude-live-verification.json`. This verifies one actual fresh Claude session, not continued-chat or restart behavior. Codex MCP reconnection/new-chat acceptance and separate backup/recovery remain pending. No implementation changes or additional full test run were needed. The context coverage watermark of zero does not mean that no decisions or work summaries exist; it means that a covered-through record sequence has not been marked.
