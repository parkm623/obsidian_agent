# One vault, one continuing project task

The user explicitly requests rebuilding the project around Claude, Codex and other AI clients reading and updating one Obsidian source of project truth. Human readability is mandatory. The user authorized implementation; do not insert repeated approval rounds. Existing uncommitted work is the starting point and must remain intact.

## Product contract

Each project has one canonical `projects/<project>/작업 현황.md`. It stores the current goal, state, owner/session and expiry, current summary, next actions, blockers, completed work, evidence and chronological handoffs in readable Markdown. Only small coordination fields live in YAML. Markdown is authoritative; SQLite remains a derived search index. Existing brief/decisions/history remain reference documents. Once initialized, current task state comes from this work note, never from a stale progress summary or client-private memory.

Use `initialize_shared_work` once with explicitly sourced context. `get_work_context` reads fresh state. `begin_work` obtains a timed session using the hash just read. `checkpoint_work` renews the session and records progress. `handoff_work` writes the next-agent handoff and releases ownership as ready/blocked/done. Done requires evidence, no blockers and no next steps. No claim of code verification is inferred from historical test counts. A later task may replace a done task through initialize with its expected_hash; old state is backed up and preserved in history. Initialize never overwrites unfinished work.

Leases are advisory for actual code editing but enforce shared-note writes across compliant MCP processes on the same local filesystem. Use OS file locks on Windows and POSIX, not a process-local RLock or a stale lockfile timeout. Expired sessions cannot write; a new claimant needs the latest hash and gets a new token. Two clients may read; only one can hold the project task. Different projects remain independent. Atomic single-document state commits avoid partial state/event transactions. Manual Obsidian edits change the hash and must be reread. No network filesystem or multi-device cloud sync locking guarantee.

Protect canonical work notes from generic MCP replace/append/restore/move/merge and backlink rewrites. Legacy current-state mutations must not produce a second authoritative status after shared work exists. Project context clearly points to shared state. Non-work notes and old clients keep compatible behavior on uninitialized projects.

## Core interfaces

`WorkStore(vault_path)` in `obsidian_agent/shared_work.py`:

- `initialize(project_name, goal, current_status, next_steps, sources=None, expected_hash=None)`
- `context(project_name)`
- `list_work()`
- `begin(project_name, agent_id, expected_hash, lease_minutes=30)`
- `checkpoint(project_name, session_id, expected_hash, current_status, next_steps, completed=None, blockers=None, evidence=None, lease_minutes=30)`
- `handoff(project_name, session_id, expected_hash, current_status, next_steps, completed=None, blockers=None, evidence=None, status='ready')`

Return JSON-compatible dicts; failures raise ValueError/OSError and MCP wrappers expose errors. Every successful state response contains `project_name`, `path`, `work_id`, `status`, `owner_agent`, `session_id`, `lease_expires_at`, `lease_expired`, `goal`, `current_status`, `next_steps`, `completed`, `blockers`, `evidence`, `sources`, `content_hash`, `content`. Lists are list[str]. Missing work context returns `initialized: false` and initialization guidance; initialized results include `initialized: true`. No silent truncation of canonical state. Inputs are bounded and invalid paths/metadata rejected.

Expose corresponding six MCP tools plus `list_shared_work`; basic CLI read/initialize/begin/checkpoint/handoff uses the same store and errors. Agent instructions and resource describe this protocol in provider-neutral language. Reconnecting any MCP client still requires client action after a server update.

## Connections

All local MCP clients launch the same server code with the same absolute `OBSIDIAN_AGENT_CONFIG` path. Generate provider setup snippets without replacing unrelated settings or embedding secrets. Detect configured clients honestly; configured is not proof of a live connection. Do not claim all AI services can connect: local MCP-capable clients can, other environments need an accessible supported bridge. No public HTTP service/auth system in this change.

## Validation

Prove two independent OS processes cannot both claim one task; same agent label does not grant another process session authority. Handoff between different real MCP subprocesses must preserve work_id and latest state. Test expiry/reclaim, stale hash, manual edits, malformed state, crash-release, backup preservation, initialization conflicts, completion prerequisites and bypass guards. Run existing suite. Migrate the two real project summaries only as dated historical state, ready and unclaimed, without inventing current implementation results. Add human links to shared work without destroying prior editorial improvements.
