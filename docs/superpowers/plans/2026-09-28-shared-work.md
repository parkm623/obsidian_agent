# Shared Work Implementation Plan

> For agentic workers: use executing-plans for root integration and dispatching-parallel-agents for independent core/client domains. User authorization covers the concrete central-work objective. Work in the current checkout because the accepted previous changes are uncommitted and are the required base; do not create a checkout that omits them, stash, commit or revert user changes.

**Goal:** Let independent AI clients continue one human-readable Obsidian task with safe ownership and handoff.
**Architecture:** A single Markdown work record per project, OS advisory lock for short read-modify-write critical sections, session leases for ownership, raw-byte hashes and backups. MCP and CLI are thin clients.
**Tech stack:** Existing Python >=3.11, stdlib, FastMCP; no extra runtime dependencies.
**Spec:** ../specs/2026-09-28-shared-work-design.md

## Global constraints

- Preserve existing code fixes and human-edited real notes.
- Never invent project state or verification evidence.
- One authoritative current task state; backups/history retain prior facts.
- Clients share one TOML path; snippets contain no secrets; no external messages.

## Review focus

- Simultaneous starts in independent processes and same owner label.
- Expiry followed by stale session writes, manual note edit conflicts.
- Generic tools bypassing work-note protections, including indirect backlinks.
- New client reads stale progress instead of canonical work state.
- Configured versus actually connected clients and stale running MCP processes.

## Tasks

- [x] Core owner: tests/test_shared_work.py red; implement shared_work.py and portable file lock; targeted tests green, including real multiprocessing and process exit recovery.
- [x] Root: tests/test_shared_work_integration.py red; register tools, central instructions/context/resources, legacy bypass guards, CLI protocol. Verify independent MCP client handoff and failures.
- [x] Client owner: tests/test_client_setup.py red; implement client_setup.py and truthful provider-neutral instructions/config snippets; verify current official formats and do not modify external configs.
- [x] Root: run full suite, independent review, address material failures. Prepare actual two-project migration with backup/hash protections and readable entry links.
- [x] Root: apply reviewed live migration, validate latest context via new process, report connection/restart boundaries, update progress evidence.

## Completion evidence

- 178 tests passed (14.171s), including independent process claim contention and independent MCP handoff.
- Review findings fixed red/green: Windows case aliases; manual edits during backup preparation; unanchored history delimiters.
- Actual Codex and Claude saved launch configurations read identical work IDs/hashes for three projects; live vault 54 notes, zero missing links.
- Existing two projects migrated from explicitly dated sources; this system's task handed off ready with no owner. Active client reconnection remains an explicit user-side step, not an unverified success claim.
- Detailed outcome: review/2026-09-28-shared-work-summary.md.
