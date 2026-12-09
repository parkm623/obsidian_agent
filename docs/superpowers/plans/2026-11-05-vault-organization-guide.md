# Vault organization and central guide implementation plan

> Use superpowers:executing-plans for inline implementation and one final review.

**Goal:** Finish the user-requested vault organization and centralize portable recording instructions.
**Architecture:** Read-only MCP guide over the existing relay protocol; explicit guarded archival of legacy notes with persisted manifest locations.
**Tech Stack:** Existing Python, unittest, FastMCP, Markdown.
**Spec:** ../specs/2026-11-05-vault-organization-guide-design.md

## Constraints and review focus

No automatic interpretation. Preserve captured source bytes, manual prose, conversation identities and message headings. Only selected registered projects. No enabling through reads. Preserve stopped status, code-hook/relay distinction, code literals and collision handling. Repeated organization and later receipt projection must not recreate obsolete paths. Keep existing dirty feature checkout; review uses `review/vault-organization-change/before`, no unrelated staging or commit.

### Task 1: Central guide

- [x] Add failing behavior tests for read-only guide, stopped/unconfigured/code-hook modes and scoped bootstrap.
- [x] Implement McpChat.guide(capture_mode), bootstrap_instructions(), MCP get_project_recording_guide; configure returns short instructions and current full guide separately.
- [x] Verify relay and registration tests; update client templates/docs from the canonical implementation.

### Task 2: Organize notes

- [x] Add failing tests for archived bridge persistence, retained manual text/code, updated cross-note links and collision preflight.
- [x] Implement explicit organize_vault(vault, project_ids), guarded snapshots/relocations and archive navigation; retain raw records and existing current source addresses.
- [x] Rehearse on a full local copy, verify immutable hashes, all current message headings, actual Markdown links and repeated rendering.
- [x] Apply to the live vault after a local backup; verify no data loss and clean conversation folders.

### Task 3: Activation and verification

- [x] Run full suite and one fresh code review, resolve important findings.
- [x] Restart exact affected old servers, verify fresh MCP stdio tools, update both Claude project instruction fields and read back.
- [x] Record actual live evidence and any remaining reconnect action; no fabricated live conversations.

## Ledger

2026-11-05: Follow-up authorization is the user's direct request to organize the existing notes and centralize the long instructions in MCP. Prior approved conversation-vault structure remains binding. Native execution continues in the existing feature checkout. Baseline copied before edits. No remote upload is part of this follow-up.

Runtime + live result: 43 obsolete notes archived; active conversation folders contain pilot12/Xcon11/SESK1. 1,045 immutable raw/receipt files and 486 current message links verified. Repeated projection/organization unchanged. Root home includes all three projects. A saved ZIP plus per-file pre-change snapshots retain original bytes. Four Important review findings reproduced and fixed: relative Markdown/.md wiki navigation, hidden-file preflight, indented-code preservation, protection of unselected generated notes. An actual escaped table-alias link case was also reproduced then fixed (seven archived links). Final active root-qualified wiki link check: zero missing targets.

Testing: final full suite 240/240 passed in33.126s. One intermediate run hit existing test_conversation_archive.ArchiveTests.test_two_processes_import_one_revision with path escapes vault in a child; isolated retry passed, then full suite passed. No runtime changes were made to that preexisting code. Fresh MCP stdio confirms get_project_recording_guide for both selected Chat projects; no synthetic live chat inserted.

Activation complete for Claude: both projects now hold the 251-character scoped bootstrap; saved, reopened and verified exact normalized text. Claude normally quit/relaunched, new MCP server PIDs16920/32308 started11:49 KST after runtime changes. No new Claude conversation sent. This Codex MCP transport was deliberately retired to prevent old-layout writes and needs one reopen to advertise the new guide tool; independent Code hooks remain active. Evidence: review/vault-organization-change/completion.json.
