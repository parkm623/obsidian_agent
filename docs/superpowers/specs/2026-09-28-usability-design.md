# Reliable Markdown-first Obsidian workflows

The user authorized comprehensive correction based on review/2026-09-28-usability-review.md. Preserve Python/SQLite and existing client compatibility while correcting the diagnosed behavior. The user wants useful note organization and visible Markdown links, not another disconnected graph layer.

## Intended behavior

- Every client targets the same configured ai-vault. Status identifies the actual source of the path and conflicting settings. Missing/invalid explicit configuration is an error rather than silently creating an empty default vault.
- Create/append and indexed reads keep search current. All enumeration/search obey ignored folders. Korean tags and substring searches work. Paths with .md are accepted. Short wiki-links resolve only when unambiguous; ambiguous targets are reported and never fabricated. Code examples do not create graph edges.
- Replacement preserves existing frontmatter when only a body is supplied, updates updated, backs up the existing version, writes atomically and supports expected_hash conflict checks. Repeated creation never overwrites a prior note. Section edits respect fenced code. Partial success is explicit.
- A project workspace has navigational links; ADRs link to their project. Project recording may update explicit current_status/next_steps, and a separate update_project_state tool maintains those sections. Never infer a summary from the first line of a log. Historical logs remain intact.
- organize_project(project_name, apply=False) returns a bounded, deterministic preview of structural links/metadata only. Applying uses the supplied plan hashes and backs up changes; it does not invent semantic relationships, rewrite history, or synthesize summaries. get_project_context returns project-scoped state and ADR paths. An agent supplies semantic summaries through update_project_state.
- move_note and merge_notes have preview-first plans, guarded source hashes, backups and backlink rewrites. Ambiguous references block applying; a merge retains source recovery material. Graph diagnostics remain separate from optional curated entity data, with complete export/import and stale-reference cleanup.
- MCP errors use isError, successful writes remain visible if index sync fails. Startup transport remains clean. Current host guidance names real tools and clearly separates Markdown links from entity relations.

## Constraints

No new runtime dependencies. Python >=3.11. Preserve existing user changes and existing public positional signatures; add optional arguments. Use temporary vaults for tests. Do not auto-rewrite semantic content in the real vault. Live config correction is authorized; any existing process still using old environment requires restart and honest reporting. Do not publish, push or merge.

## Validation

Existing 84 tests plus regressions covering real graph/path/search/safety/project flows, real MCP subprocess calls, repeated requests and conflict handling. A read-only real-vault organization preview demonstrates the intended result; applying structural changes must back up and check hashes. Preserve the original audit as evidence, and distinguish corrected defects from intentionally separate knowledge-graph features.
