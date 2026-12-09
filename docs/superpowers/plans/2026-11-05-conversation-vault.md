# Conversation Vault Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Store selected project conversations as readable title-based Markdown across supported input paths, without automatic interpretation.

**Architecture:** Keep immutable receipts/raw blobs. Introduce one conversation projection shared by hooks, relay, exports and history imports; retain the existing guarded writer and old-address bridges. Context supplies a conversation index and source text instead of WorkStore summaries.

**Tech Stack:** Existing Python >=3.11, unittest, Markdown, FastMCP; no new dependencies.

**Spec:** ../specs/2026-11-05-conversation-vault-design.md (user approved 2026-11-05 in this chat).

## Global Constraints

- Preserve raw bytes, receipt hashes, human notes and old source links.
- No automatic AI interpretation, generated knowledge, decisions or inferred conversation identity.
- Same conversation across dates stays one file; different same-title conversations stay separate.
- Empty input is visibly incomplete; never infer missing text or attachment content.
- Existing registration boundaries and backup scope remain in effect.
- Work in the current feature checkout: installed hooks point here and most existing implementation is uncommitted/untracked. A read-only baseline is saved in `review/conversation-vault-change/before`; do not stage unrelated changes or reset the checkout.

## Review Focus

- Same title from different services/keys must not merge; late messages and changed titles must not fork a conversation.
- Generated text containing wiki links, HTML, code fences or headings must not become unintended graph relations or active remote embeds.
- Manual rename/edit, failed destination write and concurrent receipt arrival must preserve original source and comments.
- Prepared/observed reply revisions and history chunks must retain exact source access while avoiding duplicate current replies.
- Old running processes and old project-home preambles must not silently restore daily layouts or stale interpretations.

### Task 1: Common conversation projection and migration

**Files:** Create `obsidian_agent/conversation_view.py`; modify `record_views.py`; create `tests/test_conversation_vault.py`; update affected old layout assertions only where the approved behavior changes.

**Interfaces:** `build_conversations(store, rows, manifest, classification, hub_target) -> (files, messages, catalog)` produces generated note bodies, source locations and deterministic catalog entries. `project_records` retains the existing API and guarded persistence.

- [x] Write failing tests for cross-day grouping, title fallback, same-title isolation, missing text, readable bodies, relay revisions, safe quoted Markdown and migration bridges.
- [x] Run `python -B -m unittest tests.test_conversation_vault` and confirm behavioral failures.
- [x] Implement common grouping/rendering, readable stable headings and generated-note/legacy redirect support.
- [x] Run focused view, history and migration tests; preserve unchanged integrity guarantees.

### Task 2: Source metadata and recording quality

**Files:** `mcp_chat.py`, `record_hooks.py`, `record_import.py`, `record_api.py`, `server.py`, tests for relay/hooks/import.

**Interfaces:** Optional `conversation_title`, `conversation_url`, `service` fields on relay sync; hook/export metadata propagation; additive `content_status`/warning response and aggregate missing-input status. Existing calls continue to work.

- [x] Write and run failing tests for optional title metadata and empty content status.
- [x] Implement validated metadata without rewriting existing raw records, and remove automatic WorkStore update instructions.
- [x] Verify all supported adapters feed Task 1, then run relay/import/hook/protocol tests.

### Task 3: Conversation-only handoff and portable reading

**Files:** `record_context.py`, `server.py`, `cli.py`, new retrieval/export helper if needed, context and portability tests.

**Interfaces:** Existing bounded context API retains revision/sequence fields but drops synthesized work state; public conversation list/read with pagination returns exact source-backed content; portable Markdown uses local relative links.

- [x] Write failing tests proving old work-state text is absent, user and reply provenance remain, and truncated output can be continued.
- [x] Implement deterministic catalog/excerpts and public reading/export routes, excluding lifecycle/generated messages from normal conversation.
- [x] Run context, API and portable output checks.

### Task 4: Live transition, review, documentation and restore verification

**Files:** A scoped transition script/report under `review/conversation-vault-change/`; README and recording docs.

- [x] Run the full suite with workspace-local TEMP/TMP; report any existing environment failures accurately.
- [x] Make an isolated copy of the two relevant projects, render and verify all source references, raw hashes, manual notes, missing-body labels and idempotence.
- [x] Request one fresh code review of the changed files against the saved baseline; resolve important findings with regression tests.
- [x] Apply the verified transition to obsidian-agent-pilot and X-con EAI using guarded writes and preserved legacy preambles. Other projects are not bulk-migrated.
- [x] Verify live hooks/new source projection and installed-server activation; do not claim live client tests that did not happen. Claude restarted and both project instructions saved/read back; current Codex MCP transport still requires app reconnect, explicitly reported below.
- [x] Create and restore a new local backup of the transitioned data and publish/upload through the existing authorized Drive procedure if available.
- [x] Update docs and completion evidence; preserve unrelated uncommitted work.

## Execution ledger

2026-11-05: The user approved implementation and existing-note transition. Proceeding inline without another approval round. Baseline files copied (75 files). Initial baseline run failed because sandbox temporary directories rejected child writes; rerun uses `.test-tmp` inside the workspace. This is an environment workaround, not a test waiver.

2026-11-05 10:28 KST — Tasks 1–3 complete: common renderer, metadata/quality, source-only context, paginated read/export. Initial new tests failed, then passed; review regression tests also observed RED→GREEN. Full suite: 230 tests passed in 32.380 seconds in unrestricted process environment; sandbox loopback/stdio failures were environmental and are resolved by this run.

Ruling: Keep this existing feature checkout without staging/committing unrelated user work — installed hooks depend on this path and baseline code was largely untracked. Cost: review uses the preserved before/ snapshot instead of a clean Git range.
Ruling: Preserve unmapped legacy session notes and comments in place rather than assign them to conversations by date — date is not identity. Cost: old navigation files can remain visible, while the project home lists only source conversations.

Final review: one fresh read-only reviewer (conversation_code_review, gpt-6-astra). Fixed all four Important findings: preserve interleaved export-import order including revisions; Markdown-compatible fences and code spans; reject conflicting relay service metadata before saving; preserve literal code during portable export. Four reproductions failed before fixes and passed afterward, with the 230-test suite green. An additional multi-heading bridge ordering regression failed then passed; sorted alias addresses now regenerate idempotently on first transition.
Final: minor (deferred): transition verification can report a retry-required failure if a concurrent input arrives between its independently locked projection and verification. Existing raw bytes and guarded notes stay safe. Operational transition was performed with old MCP servers stopped and verified a stable sequence for both projects.
Final: Ruling: live server replacement, hook execution, backup restoration, and full service transcript completeness are operational evidence, not code-review claims. Validate completed operations separately; do not infer service-original completeness.

Live transition 2026-11-05: pilot345 records/300 source links/12 conversations and Xcon137 records/137 links/11 conversations. Original receipt/raw hashes unchanged, prior source headings and 99 manual suffixes preserved, second rebuild wrote nothing. Two missing Xcon user bodies remain visibly unknown. Old project preambles archived, root README and AGENTS updated with guarded original backups. No bulk migration of other projects.

Activation: eleven verified old Python MCP server processes for this repo were stopped so they cannot regenerate daily notes. This active Codex connection returned Transport closed afterward; this Codex app still needs one reconnect/reopen to load the new tool list. Code hooks launch fresh processes: the user's actual Drive approval was captured in the existing titled note, and the final status shows 347 pilot receipts with no integrity errors. No fabricated human live input was added.

Claude Desktop was normally quit and relaunched. Its two replacement MCP servers started after the final runtime changes. The X-con and Obsidian Chat trial project instructions were replaced with their scoped conversation-only templates; each was reopened and read back after saving. No new live Claude conversation was sent, so activation and saved instructions are verified, not end-to-end Claude message capture.

Backup: both post-transition ZIPs were restored locally. Initial Drive upload was rejected by automatic approval review; the user then explicitly approved both exact project payloads and the existing folder with “두 프로젝트 모두 업로드”. Uploads succeeded, remote metadata matched, both archives were downloaded again, their SHA-256 values matched, and both remote copies restored with all captured records/source links intact. Verified evidence was published to the live vault backup status. See `review/conversation-vault-change/published-backups.json` and the per-project remote restore reports. Pilot snapshot: 345 receipts/300 links, Drive file 1-kMup1XNklYlK3B9KJaJRwfBnxObh92N. Xcon snapshot: 137 receipts/137 links, Drive file 14KX3nYPY7q45iDYAV1UB_kNZDreJ1ryR. The final live status has two later pilot receipts beyond that snapshot; these remain local and are not claimed included in the uploaded ZIP. Existing scheduled backup configuration was not changed.

Completion evidence: `review/conversation-vault-change/verification.json`, `final-live-status.json`, `claude-instructions-activation.json`, `active-server-processes.json`, and `final-suite.log`. Full suite remains 230/230; subsequent changes were documentation, client instructions and operational evidence only. Remaining user action: reconnect/reopen Codex once. Known collection limits remain explicit, including two historical Xcon user bodies that were not captured.

Post-restart verification 2026-11-05: user reopened Codex. The updated MCP conversation list/read tools and recording-status/original-read calls all responded successfully. The actual input “다시 열었어” is sequence 351 in the same titled conversation; status has no integrity errors. The prior reconnect action is resolved; no remaining user setup action for this transition.
