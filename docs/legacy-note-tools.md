> 과거 구현 참고용입니다. 아래 도구·명령은 현재 실행 안내가 아닙니다. 현재 안내는 [프로젝트 기록](recording.md)을 따릅니다.

# 기존 노트 도구 참고

이 문서는 중앙 작업 도입 전 도구의 참고 자료입니다. 현재 사용 흐름과 연결 설정은 루트 README를 우선합니다. 작업 현황을 초기화한 프로젝트에서는 예전 상태 갱신 도구 대신 공통 작업 프로토콜을 사용합니다.

# Obsidian Agent MCP Server

Local MCP server for managing an Obsidian vault as a personal knowledge system.

The server keeps your Markdown vault as the source of truth, then adds a local
SQLite index for search, note graph diagnostics, curated knowledge graph data,
safe edits, audit logs, and restorable backups.

## Requirements

- Python with `fastmcp` installed
- Dependencies from `requirements.txt`

```powershell
pip install -r requirements.txt
```

This project uses only the Python standard library beyond `fastmcp`.

## Everyday Use

Start with `get_system_status()` to confirm the **actual vault** and configuration
warnings. For project work, `get_project_context(project_name)` returns the current
summary, bounded recent-log evidence and decision paths. `search_context(query,
project_name=...)` returns matching excerpts; use `read_note_details(title)` for
complete content and a hash suitable for safe editing.

- **Update current state:** `update_project_state(project_name, current_status,
  next_steps)` maintains the current summary without deleting logs.
- **Record history:** `log_project_update(..., current_status=..., next_steps=...)`
  can record a historical entry and an explicitly provided current state together.
- **Organize links:** `organize_project(project_name)` previews metadata and
  brief-centered navigation. Review the diff, then call it with `apply=True` and
  the returned `expected_hashes`. Summaries and semantic links are not invented.
- **Move or merge:** `move_note(source, target)` / `merge_notes(source, target)`
  preview every affected wiki backlink. Apply with the preview's `expected_hashes`.
  Ambiguity, stale hashes or an oversized preview block application. After a
  cross-project move, organize both projects to refresh their managed navigation.
- **Edit safely:** preview first, then pass `content_hash` as `expected_hash` to
  `replace_note` or `replace_section`. Existing content is automatically backed up.

The Markdown wiki-link graph is what these organization tools maintain. The
optional SQLite entity graph is a separate data model: adding entities or
relations does **not** create Markdown links visible in Obsidian.

Optional editable install:

```powershell
pip install -e .
```

After installation, the CLI is available as:

```powershell
obsidian-agent rebuild
obsidian-agent search "ranking"
```

## Vault Path

By default, the server uses a project-local `obsidian_vault` folder.

Set `OBSIDIAN_VAULT_PATH` to point at your real Obsidian vault:

```powershell
$env:OBSIDIAN_VAULT_PATH="C:\Users\minso\Documents\Obsidian Vault"
```

You can also use a TOML config file. By default the server looks for
`obsidian_agent.toml` next to `server.py`; set `OBSIDIAN_AGENT_CONFIG` to use a
different path.

```toml
vault_path = "C:/Users/minso/Documents/Obsidian Vault"
ignored_folders = [".obsidian_agent", ".trash", "templates"]
```

`OBSIDIAN_VAULT_PATH` takes precedence over `vault_path` from the config file.
Conflicting settings are reported in `get_system_status().warnings`. Relative
TOML vault paths resolve beside the TOML file. Invalid explicit settings and
missing explicitly configured vaults fail clearly instead of creating an empty
vault somewhere else. Create the intended vault directory before connecting.

Prefer setting `OBSIDIAN_AGENT_CONFIG` in all MCP clients to the same TOML file
instead of copying vault paths into multiple client configurations. A running
server retains its startup configuration; reconnect it after configuration or
server-code changes. Codex stores local MCP command/environment settings in
`~/.codex/config.toml`; see the [official MCP configuration guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

The server stores internal data under:

```text
.obsidian_agent/
  index.sqlite3
  audit.log
  backups/
```

Files under `.obsidian_agent` are excluded from note indexing.

## Run

```powershell
python server.py
```

The server runs with MCP `stdio` transport.

Example MCP client configuration:

```json
{
  "mcpServers": {
    "obsidian-agent": {
      "command": "python",
      "args": ["C:\\Users\\minso\\Desktop\\Min\\Dev\\github\\obsidian_agent\\server.py"],
      "env": {
        "OBSIDIAN_VAULT_PATH": "C:\\Users\\minso\\Documents\\Obsidian Vault"
      }
    }
  }
}
```

If `python` is not on PATH, replace it with the full Python executable path.

## Test

```powershell
C:\Users\minso\AppData\Local\Python\pythoncore-3.14-64\python.exe -m unittest test_server.py
```

Or run unittest discovery against the split test package:

```powershell
C:\Users\minso\AppData\Local\Python\pythoncore-3.14-64\python.exe -m unittest discover
```

The tests use temporary vaults and do not touch your real Obsidian vault.

Test files are split by responsibility:

```text
tests/
  helpers.py
  test_server_integration.py
  test_utilities.py
```

`test_server.py` remains as a compatibility entry point for the older single-file
test command.

## Project Structure

```text
server.py                 MCP tool/resource/prompt registration and CLI compatibility
obsidian_agent/
  cli.py                  CLI argument parsing and command dispatch
  config.py               TOML/env configuration loading
  notes.py                Note path, frontmatter, tag, and wiki-link helpers
  index.py                SQLite schema, FTS, and index row helpers
  services.py             Note search, index sync, graph, and status services
  knowledge.py            Curated entity/relation graph persistence
  extraction.py           Rule-based entity and relation proposals
  safety.py               Safe edits, backups, restore, and audit logs
  workflows.py            Daily notes, inbox capture, and personal workflows
  organization.py         Bounded project context and guarded navigation plans
  refactoring.py          Guarded moves/merges with wiki backlink updates
tests/                    Integration and unit tests
```

## CLI

The CLI exposes small maintenance commands. These run without starting the MCP
server.

```powershell
python server.py rebuild
python server.py sync
python server.py search "ranking" --limit 5
python server.py graph
python server.py graph --resolved-only
python server.py missing-links
python server.py orphans
python server.py knowledge-graph
python server.py export-kg
python server.py status
```

Use the same `OBSIDIAN_VAULT_PATH` environment variable for CLI commands.
If installed with `pip install -e .`, replace `python server.py` with
`obsidian-agent`.

## Core Tools

### Note Files

- `create_note(title, content, tags=None)`
- `append_to_note(title, content)`
- `create_daily_note(day=None)`
- `capture_inbox(content, source="")`
- `add_review_item(content, source="")`
- `list_review_queue()`
- `complete_review_item(line)`
- `read_note(title)`
- `list_notes()`
- `search_notes(query)`

Titles may include `/` for folders. Invalid Windows filename characters are
sanitized, and paths are constrained to the configured vault.

`create_daily_note()` creates `Daily/YYYY-MM-DD.md` with a daily template.
`capture_inbox()` appends timestamped capture items to `Inbox.md`.
`add_review_item()` appends unchecked review tasks to `Review Queue.md`, and
`list_review_queue()` returns pending review items with source metadata and line
numbers. `complete_review_item()` marks one pending item done by line number.

### Project Memory

- `create_project_workspace(project_name)`
- `log_project_update(project_name, content)`
- `record_project_decision(project_name, decision, rationale="")`
- `capture_project_idea(project_name, idea)`
- `get_project_context(project_name)`
- `update_project_state(project_name, current_status, next_steps=None)`
- `organize_project(project_name, apply=False, expected_hashes=None)`

These tools are designed for agents working inside another development project.
They create and update project-specific notes following the shared vault
taxonomy (see the vault's `AGENTS.md` and `_templates/`):

```text
projects/<project_name>/
  brief.md        무엇을·왜 (목적, 범위, 제약)
  progress.md     현재 상태 + 최근 로그(최신이 위) + 다음 할 일 + 아이디어
  playbook.md     이 프로젝트에서 AI를 다루는 방식
  decisions/
    NNNN-*.md      결정 하나당 ADR 파일 하나 (왜 이렇게 설계했나)
```

- `create_project_workspace()` seeds `brief.md`, `progress.md`, `playbook.md`,
  and an empty `decisions/` folder.
- `log_project_update()` prepends a timestamped bullet under progress.md's
  "최근 로그 (최신이 위)" (newest on top).
- `record_project_decision()` creates the next `decisions/NNNN-*.md` ADR file,
  auto-incrementing the number. Optional `supersedes` references an existing ADR
  in the same project without editing its accepted historical text.
- `capture_project_idea()` adds an idea under progress.md's "아이디어 / 나중에".

Use them when an agent should record implementation progress, architectural
decisions, open ideas, or context from a separate codebase into Obsidian.

Agents do not need per-project copied instructions to discover the intended
workflow. This MCP server exposes its own usage guide:

Resource:

- `vault://project-memory-guide`

Prompt:

- `project_memory_prompt(project_name)`

An agent should read the guide/prompt and map natural language requests such as
"record this decision", "log today's changes", or "save this idea" to the
project memory tools.

### Indexing And Search

- `rebuild_note_index()`
- `sync_note_index()`
- `get_indexed_notes()`
- `search_indexed_notes(query, limit=10)`

`rebuild_note_index()` scans all Markdown notes. `sync_note_index()` updates only
added, changed, and removed notes by comparing content hashes.
Normal MCP note writes synchronize automatically. Indexed searches, graph reads,
and status synchronize before returning, so external Obsidian edits are visible.
Explicit sync/rebuild remain available for maintenance. All normal listing and
search operations exclude configured ignored folders and internal backups.
Korean substring search supplements FTS; this is keyword search, not embeddings.

The index captures:

- path
- title
- modified time
- size
- SHA-256 content hash
- Obsidian tags
- wiki links
- FTS5 searchable title/content

### Obsidian Graph

- `get_note_graph(include_unresolved=True)`
- `find_missing_links()`
- `find_orphan_notes()`

The graph is built from indexed `[[Wiki Links]]`.
Short names and frontmatter aliases resolve when unambiguous; explicit relative
paths and `.md` extensions are supported. Use a leading `/` for an unambiguous
vault-root target. Ambiguous edges include their candidate paths. Fenced and
inline code examples do not create graph relationships.

Missing links are unresolved targets grouped by source notes. Orphan notes are
notes with no incoming or outgoing resolved note links.

### Knowledge Graph

- `upsert_entity(name, entity_type="Concept", observations=None)`
- `add_relation(source, relation, target)`
- `get_knowledge_graph()`
- `export_knowledge_graph()`
- `import_knowledge_graph(data, merge=True)`
- `propose_entities_from_note(title)`
- `accept_entity_proposals(title, min_confidence=0.6, link_note=False, relation="references")`
- `propose_relations_from_note(title)`
- `extract_with_provider(title, provider="rule_based")`
- `link_note_to_entity(title, entity_name, relation="references")`
- `get_entity_notes(entity_name)`

The knowledge graph is curated separately from the note-link graph. Entity
proposals are non-writing suggestions; use `upsert_entity()` to store approved
entities, or `accept_entity_proposals()` to store suggestions above a confidence
threshold. When `link_note=True`, accepted entities are also connected back to
the source note.

### Safe Editing

- `preview_note_update(title, new_content)`
- `replace_note(title, new_content, reason="")`
- `preview_replace_section(title, heading, new_body)`
- `replace_section(title, heading, new_body, reason="")`

Preview tools return unified diffs without writing. Replace tools write audit
log entries and sync the note index after saving.
Previews also return the exact prepared `new_content` and current `content_hash`.
Body-only replacements preserve YAML; updates refresh its `updated` date.
Existing-note replacements and restores automatically create backups. A stale
`expected_hash` is rejected before changing the note. Do not force a stale edit.

Move/merge plans include hashes for their complete scope and recovery backups.
Multi-file changes are not a filesystem transaction: a mid-operation I/O failure
reports partial saved paths and backup metadata. Read these before retrying or
restoring. If only index synchronization fails after a save, the response says
the content was saved; retry `sync_note_index`, not the write.

### Backup And Restore

- `backup_note(title, reason="")`
- `restore_note_version(backup_id, reason="")`
- `list_audit_log(limit=50)`
- `list_note_backups(title=None)`
- `get_backup_metadata(backup_id)`

Backups are stored under `.obsidian_agent/backups`. Restore writes an audit log
entry and syncs the index afterward.

### Status

- `get_system_status()`

Returns a compact operational summary with note count, missing link count,
orphan note count, entity/relation counts, backup count, and recent audit log
entries.

### MCP Resources And Prompts

Resources:

- `vault://status`
- `vault://graph-summary`
- `vault://project-memory-guide`

Prompt:

- `safe_edit_prompt(title, requested_change)`
- `project_memory_prompt(project_name)`

These expose status, graph summaries, and a safe-edit workflow to MCP clients
that support resources and prompts.

## Recommended Workflow

1. Set `OBSIDIAN_VAULT_PATH`.
2. Check `get_system_status()` for the expected vault and warnings.
3. Read `get_project_context()` and `search_context()` for relevant evidence.
4. Use `organize_project()` for structural navigation previews, then apply reviewed hashes.
5. Use `preview_*` before edits and pass the returned content hash when applying.
6. Use `update_project_state()` for current summaries and `log_project_update()` for history.
7. Use optional curated graph tools only when separate entity data is requested.

## Safety Notes

- The server rejects paths outside the configured vault.
- `.obsidian_agent` internals are excluded from indexing.
- Existing-content replacements back up automatically; reviewed hashes guard edits.
- Audit logs are append-only JSONL records, not a full version history by
  themselves. Use backups for restoration.
