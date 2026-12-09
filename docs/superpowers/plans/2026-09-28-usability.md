# Usability correction implementation plan

> Execution: focused parallel domains under dispatching-parallel-agents; root integrates server/config/client changes and reviews all domains. The user explicitly authorized implementation of the completed audit. Work in the existing feat/vault-taxonomy-alignment checkout, keeping all prior unrelated changes. No additional approval rounds or commits are required for reversible implementation.

**Goal:** Make note organization produce reliable, navigable Markdown and consistent MCP results.
**Architecture:** Existing modules retained. Add focused organization and refactoring modules where needed. SQLite is a cache plus optional explicitly separate entity store.
**Tech stack:** Python >=3.11, existing mcp/FastMCP, SQLite, unittest.
**Spec:** docs/superpowers/specs/2026-09-28-usability-design.md

## Global constraints

- No new runtime dependencies; preserve public positional APIs and user changes.
- Tests use temporary vaults. Real-vault reads only until guarded structural plan is reviewed by the agent.
- Do not fabricate summaries or semantic links. Use hashes/backups for existing-content changes.

## Review focus

- Duplicate filenames/aliases and relative paths must not silently link to the wrong note (Task 1).
- Korean input, ignored folders and .md paths must agree across search/read (Task 1).
- Repeated requests, fenced headings and stale hashes must not lose data (Tasks 2, 4).
- Existing customized project documents and histories must survive organization (Task 3).
- Actual MCP transport must flag failures and identify the intended vault (Task 4).

## Task 1 — note resolution/search/index

Owner: graph_search. Files: notes.py, index.py, services.py, tests/test_graph_search_regressions.py.
Interfaces: preserve existing functions; list_notes_in_vault and search_notes_in_vault accept optional ignored_folders; rows may carry aliases; graph edges may add ambiguity metadata. Export resolve_wiki_link(target, source_title, notes) -> dict with target, resolved, ambiguous, candidates for later refactoring.
- [x] Write regression tests and demonstrate failures for short/ambiguous links, Korean tags/search, ignored backups, extension paths and duplicate creation paths.
- [x] Implement scoped fixes; full domain tests green.

## Task 2 — safe edits

Owner: safe_edits. Files: safety.py, tests/test_safety_regressions.py.
Interfaces: existing preview functions add content_hash; write_note_replacement and write_section_replacement retain existing parameters and add expected_hash=None, backup_path=None; frontmatter preserved on body-only replacement; atomic_write_text(path, content) available to other modules.
- [x] Write regressions and demonstrate failures for code fences, automatic backups, preserved metadata, stale hash rejection and atomic writes.
- [x] Implement and verify legacy safety tests plus regressions.

## Task 3 — project organization

Owner: project_workflows. Files: workflows.py, organization.py, tests/test_project_organization.py.
Interfaces: update_project_state(vault_path, project_name, current_status, next_steps=None) -> str; log_project_update optionally accepts current_status=None,next_steps=None; get_project_context(vault_path, project_name) -> dict; organize_project(vault_path, project_name, apply=False, expected_hashes=None) -> dict. Local import safe writing functions at execution boundaries is permitted. Record ADR supersedes as optional argument. Do not alter server.py.
- [x] Write regressions for project links, explicit state update, metadata and idempotent guarded previews, customized sections and logs preserved.
- [x] Implement and verify project tests.

## Task 4 — integration, configuration, knowledge and refactoring

Owner: root. Files: server.py, config.py, cli.py, knowledge.py, refactoring.py, corresponding new tests, README and agent guidance.
- [x] Add failing boundary tests for immediate search, live MCP errors, .md reads, exports and configuration diagnostics.
- [x] Integrate safe helpers, automatic sync and MCP boundary error conversion; preserve Python-call compatibility.
- [x] Implement guarded rename/merge plans with backlinks and restore backups, including ambiguity rejection.
- [x] Correct the user-authorized MCP environment configuration with backup and readback.
- [x] Align agent instructions with actual tools and Markdown-first workflow.
- [x] Run complete suite plus live MCP and organization preview against intended vault; review diffs and resolve material findings.

## Progress / rulings

- Baseline: 84 tests passed during audit; current feature branch source files clean, unrelated deleted samples/config and tracked bytecode preserved.
- Scope ruling: knowledge graph remains explicitly separate; no automatic semantic graph fabrication.
- Workflow ruling: summaries come from explicit agent input, never heuristic truncation of logs.
- Execution ruling: scoped parallel agents edit disjoint production modules. Root alone owns server and integration tests.

- Final verification: 152 tests passed through the compatibility entrypoint; git diff --check passed. Live configured MCP exposes 49 tools and indexes 43 intended-vault notes.
- Real-vault application: 35 reviewed structural changes applied with 35 byte-verified backups; independent content preservation passed; repeat preview yields zero changes. Orphans decreased from 38 to 6.
- Runtime handoff: current Codex MCP connection remains the old process. Reconnect/restart required; no active app process was terminated.
- Detailed outcome: review/2026-09-28-implementation-summary.md.
