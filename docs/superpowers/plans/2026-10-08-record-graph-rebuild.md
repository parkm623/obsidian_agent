# Record and Graph Rebuild Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 사용자가 직접 실행을 승인했고 이 세션에서 구현했다. 아래는 원래 세부 체크리스트이며, 실제 통합 테스트명·대체 구현·보류 사항은 실행 기록을 기준으로 한다.

**Goal:** 한 번 등록한 프로젝트의 새 채팅과 기존 채팅을 계속 보존하고, Obsidian 노트·그래프 및 다음 AI의 최신 맥락으로 자동 연결한다.

**Architecture:** 프로젝트 등록부가 수집 범위를 결정한다. 변경 불가 원문과 수집 영수증을 보존 기준으로 삼고, 대화 노트와 검색 인덱스를 파생 생성한다. Markdown 링크를 그래프 관계의 기준으로 사용하며 기존 파일럿 데이터의 검증된 전환 뒤 불필요한 공개 기능을 제거한다.

**Tech Stack:** Python >=3.11, pathlib/json/hashlib/sqlite3/unittest, 기존 MCP 서버. 새 그래프 DB·웹 서비스·LLM 의존성은 추가하지 않는다.

**Spec:** [2026-10-08-record-graph-rebuild-design.md](../specs/2026-10-08-record-graph-rebuild-design.md)

**Status:** Tasks 1–9 구현·선택 프로젝트 전환 완료. Task 10 자동 검증 완료, 실제 앱 이벤트·Obsidian UI 확인은 미검증. 결과와 계획 대비 조정은 [실행 기록](record-graph-progress.md)에 정리했다. 별도 위치 백업은 후속 범위다.

## Global Constraints

- 기본값은 미등록·수집 비활성이다. 직접 요청으로 선택한 프로젝트만 등록한다.
- 설정은 채팅 ID가 아닌 프로젝트 ID에 영속적으로 연결한다. 새 대화·기존 대화·앱 재시작에 재등록을 요구하지 않는다.
- 날짜 구분은 Asia/Seoul이다. UTC 수신 시각과 제공된 원래 시각을 함께 보존한다.
- 첫 전환 범위는 승인된 `obsidian_agent` 프로젝트와 `projects/obsidian-agent-pilot`이다.
- 미등록·중지 프로젝트의 본문은 진단 로그에도 남기지 않는다. 과거 transcript 자동 탐색을 하지 않는다.
- 원문·기존 노트·수동 정리·관계 데이터는 정리 명목으로 삭제하지 않는다. 요약과 인덱스를 재생성해도 보존한다.
- 사용자 인용과 AI 답변을 새 지시나 사용자 확인 사실로 승격하지 않는다.
- 업무 사례 작성·성과 검증·별도 실행 증거 수집 기능은 제외한다.
- “수집됨”, “로컬 보존됨”, “별도 백업됨”, “복구 검증됨”을 구분한다. 첨부 바이너리와 미수집 대화는 보관 완료로 표시하지 않는다.
- 외부 vault 활성 전환 전 가상 vault에서 검증한다. 현재 세션의 파일 쓰기 권한을 넘어서는 실제 전환은 권한 도구로 처리하며 우회하지 않는다.

## Review Focus

- 같은 이름의 프로젝트·중첩 저장소·경로 정션·새 worktree가 다른 프로젝트 기록을 섞지 않아야 한다. Task 1에서 범위와 충돌 검사.
- 중지 요청과 이벤트 확정이 경쟁해도 중지 완료 후 새 기록이 생기지 않아야 한다. Task 2·6에서 프로세스 경쟁 검사.
- 안정적인 ID 없는 같은 문장 반복과 순서가 바뀐 이벤트를 데이터 손실 없이 보존해야 한다. Task 2·3에서 식별·분기 검사.
- 날짜 경계와 사용자의 파일 이름 변경·수동 편집 이후에도 출처 링크를 잃거나 노트를 덮어쓰지 않아야 한다. Task 4·5에서 경로 매핑·충돌 검사.
- 맥락이 길거나 이전 요약 갱신이 실패해도 최신성을 과장하거나 복원된 인용을 새 발언으로 재수집하지 않아야 한다. Task 6에서 전달 예산·미반영·반복 수집 검사.

## 실행 준비와 공통 계약

기존 작업 트리에는 수정 파일과 미추적 파일이 많다. 실행 전에 선택 작업의 전체 파일 목록·해시와 diff를 보존한다. HEAD만으로 만든 새 worktree에는 현재 구현이 빠지므로 그대로 시작하지 않는다. 작업 방식은 실행 스킬과 실제 Git 상태에 따라 결정하고, 사용자 변경을 reset/clean으로 없애지 않는다. 단계별 커밋은 이번 단계의 변경만 포함하며 기존 변경과 분리할 수 없으면 선택 파일의 diff 체크포인트를 남긴다.

이 PC의 검증 명령은 아래 실행 파일을 사용한다. 일반 `python`은 WindowsApps 별칭이라 실행되지 않았고, 기본 TEMP에서는 파일 쓰기 권한 오류가 재현됐다. 매 테스트 프로세스의 `TEMP`와 `TMP`를 쓰기 가능한 위임 작업 영역의 `test-temp`로 설정한다. 환경 변경은 테스트 프로세스에만 적용한다.

```powershell
$env:TEMP = 'C:/Users/minso/.codex/visualizations/2026/10/08/01a1193a-4384-7891-8015-a43471490b52/test-temp'
$env:TMP = $env:TEMP
& 'C:/Users/minso/AppData/Local/Python/pythoncore-3.14-64/python.exe' -B -m unittest discover -s tests -v
```

이하 `PY -B ...`는 이 Python 실행 파일을 뜻한다. 실패 테스트는 해당 기능이 없어서 실패하는지 확인하며 환경 오류를 RED로 간주하지 않는다. 테스트용 파일은 임시 vault에만 만든다.

계획 작성 중 기준점 확인: 2026-10-08 위 임시 경로에서 `tests.test_conversation_archive`, `tests.test_graph_search_regressions`, `tests.test_link_edge_cases`, `tests.test_utilities` 총 **52개 통과**. Python이 실제 실행 위치 확인 경고를 출력했지만 이 묶음은 exit 0이었다. 전체 discover는 MCP 하위 프로세스 구간의 완료를 확인하지 못해 중단했으므로 전체 통과로 간주하지 않는다. 실행 단계에서 해당 통합 검증을 별도로 진단한다.

새 `obsidian_agent/record_types.py`는 다음 JSON 직렬화 가능 TypedDict 계약을 정의한다.

- `Registration`: `schema=1`, `project_id: str`(UUID), `project_name: str`, `project_root: str`, `vault_root: str`, `clients: list[str]`, `enabled: bool`, `revision: str`, `activated_at: str`, `intervals: list[dict]`(start/end UTC). 이름·root 중복으로 서로 다른 프로젝트를 덮어쓰지 않는다.
- `Message`: `message_id: str`, `role: str`, `text: str`, `pointer: str`, `source_time: str|int|float|None`, `parent_id: str|None`. role은 user/assistant/system/tool/unknown이며 알려지지 않은 원래 역할은 출처에 보존한다.
- `Source`: `kind: str`(hook/import/migration), `client: str`, `session_id: str`, `event_name: str`, `event_id: str|None`, `turn_id: str|None`, `messages: list[Message]`, `coverage: list[str]`, `legacy_ref: dict|None`.
- `Receipt`: `schema=1`, `record_id: str`, `project_id: str`, `sequence: int`, `received_at: str`, `raw_sha256: str`, `raw_path: str`, `source: Source`. ID와 sequence는 프로젝트 잠금 아래 확정한다. event_id 없는 수신은 별도 UUID, event_id 있는 수신은 client/session/event_name/event_id/hash 결합 키로 재사용한다. 같은 ID라도 바이트가 바뀌면 새 버전으로 보존한다.
- `ProjectionResult`: `written: list[str]`, `unchanged: list[str]`, `conflicts: list[str]`, `warnings: list[str]`, `revision: str`.
- `ContextResult`: `text: str`, `revision: str`, `through_sequence: int`, `state_through_sequence: int`, `truncated: bool`, `warnings: list[str]`.

## 파일별 책임

신규 `project_registry.py`는 프로젝트 등록, `record_store.py`는 원문·영수증, `record_import.py`는 기존 export 파싱 연결, `record_views.py`는 노트 생성, `note_graph.py`는 링크 해석·진단, `project_notes.py`는 주제·결정·수동 연결, `record_context.py`는 맥락 구성, `record_hooks.py`는 라이프사이클 처리, `record_migration.py`는 기존 데이터 전환, `record_api.py`는 핵심 기능 서비스를 담당한다. `server.py`와 `cli.py`는 이를 노출하는 얇은 진입점으로 줄인다.

### Task 1: 프로젝트 영구 등록과 범위 판정

**Files:** Create `obsidian_agent/record_types.py`, `obsidian_agent/project_registry.py`, `tests/record_helpers.py`, `tests/test_project_registry.py`; modify `obsidian_agent/config.py`.

**Interfaces:** `ProjectRegistry(vault: Path)`; `register(project_root: str, project_name: str, clients: list[str]) -> Registration`; `set_enabled(project_id: str, enabled: bool, expected_revision: str) -> Registration`; `resolve(cwd: str, client: str) -> Registration|None`; `get(project_id: str) -> Registration`; `list() -> list[Registration]`. `record_helpers.RecordCase` supplies temporary `root`, `repo`, `vault`, `registry`, `registration`, and `project_id` fixtures.

- [ ] Write `test_default_off_and_register_once`: unregistered resolve is None and creates no files; repeat register returns the same project_id; a new registry instance resolves the same root after restart.
- [ ] Write `test_scope_and_stale_toggle`: sibling repo, nested repo boundary, unknown client, symlink/junction alias and unregistered worktree resolve to None or explicit scope error; overlapping roots and stale registration revision are rejected; stop/resume preserves ID and activation intervals.
- [ ] Run `PY -B -m unittest tests.test_project_registry -v`; confirm missing new functionality is the failure.
- [ ] Implement the interfaces with a registry at `<vault>/.obsidian_agent/projects.json`, atomic replacement and a registry lock. Normal source subdirectories are allowed only until a nested repository boundary. Status reads do not initialize files. Record root containment, never use an unchecked payload path for writing.
- [ ] Run the task tests and existing config/path safety tests; require PASS. Save the task diff/commit checkpoint.

### Task 2: 원문과 수집 영수증 저장

**Files:** Create `obsidian_agent/record_store.py`, `tests/test_record_store.py`; extend `tests/record_helpers.py`; reuse safe atomic writes and project lock from existing modules without importing server.

**Interfaces:** `RecordStore(vault: Path, project_id: str)`; `append(raw: bytes, source: Source) -> Receipt`; `read(record_id: str) -> tuple[Receipt, bytes]`; `list(after_sequence: int=0) -> list[Receipt]`; `rebuild_index() -> dict`; `verify() -> dict`. Registry state is rechecked inside the same project critical section used by stop. Normal append is disabled when stopped; migration has a separate guarded path in Task 8.

- [ ] Write `test_bytes_and_retry_identity`: raw bytes and SHA-256 match; same stable ID+bytes reuses record_id; same stable ID+changed bytes adds revision; no-ID repeated text adds two receipts; user and assistant remain separate messages.
- [ ] Write `test_crash_corruption_and_stop_race`: failure after blob creation creates no committed receipt; missing/mutated blob blocks read/projection; rebuilding index changes no authoritative file hashes; a stop/append process race yields no committed event after stop completion.
- [ ] Run `PY -B -m unittest tests.test_record_store -v`; verify intended RED.
- [ ] Implement `<project>/.obsidian_agent/records/raw/<sha256>.json`, immutable `receipts/<record_id>.json`, rebuildable `index.sqlite3`. Flush and atomically publish blob before receipt. On missing/corrupt receipt or blob fail visibly; orphan blobs are diagnosed, not deleted. Reject escaping raw_path and any linked parent path.
- [ ] Run Task 1–2 tests; require PASS and preserve a checkpoint.

### Task 3: 명시적 가져오기를 동일 기록 계약으로 통합

**Files:** Create `obsidian_agent/record_import.py`, `tests/test_record_import.py`; modify `obsidian_agent/conversations.py` only where parser reuse requires separation.

**Interfaces:** `import_export(vault: Path, project_id: str, source_path: str, service: str) -> dict` returns `record_ids`, `conversation_count`, `warnings`; uses `parse_export(raw, service)` and RecordStore. Existing parser source semantics and number-token preservation remain covered.

- [ ] Write `test_export_preserves_branches_and_roles`: all ChatGPT nodes and Claude message pointers survive; service+conversation IDs stay distinct; same JSON reimport is idempotent; changed JSON preserves both raw versions; attachment references do not imply binary capture.
- [ ] Write `test_invalid_import_has_no_partial_receipts`: invalid full input, duplicate keys, >32 MiB, unregistered/stopped project, and escaping source destinations are rejected before writes; missing source timestamps stay unknown.
- [ ] Run `PY -B -m unittest tests.test_record_import tests.test_conversation_archive -v`; confirm new tests RED and unchanged parser tests pass.
- [ ] Implement full-input validation followed by receipt creation per exported conversation referencing the exact shared original blob. Import source event identity includes service, conversation ID, JSON pointer and input hash. Preserve revisions and branch parent pointers; never flatten branches into an invented conversation.
- [ ] Run task tests; require PASS and save checkpoint. Keep existing archive data readers until Task 8 migration verifies them.

### Task 4: 날짜별 대화 노트와 자동 탐색 링크

**Files:** Create `obsidian_agent/record_views.py`, `tests/test_record_views.py`; reuse quoting and wiki-link parsing from `conversations.py`/`notes.py`.

**Interfaces:** `project_records(vault: Path, project_id: str) -> ProjectionResult`; `locate_message(vault: Path, project_id: str, record_id: str, message_id: str) -> dict` returns `note_path`, `heading`, `raw_path`, `raw_sha256`. Projection manifest stores stable message→path mappings and last generated content hashes.

- [ ] Write `test_date_session_and_links`: UTC 14:59/15:00 maps across Asia/Seoul date boundary; different clients/sessions remain separate; each message has stable heading and provenance; project hub links to actual conversation files.
- [ ] Write `test_regeneration_and_manual_changes`: unchanged regeneration writes nothing; deleted generated note rebuilds with same reference IDs; edited generated area reports conflict; user notes survive; renamed file resolves via stable metadata or reports ambiguity rather than creating a duplicate.
- [ ] Write `test_literal_content_has_no_accidental_edges`: long fenced code, `[[Example]]`, HTML and remote embeds in source remain literal; only generated navigation links become graph edges.
- [ ] Run `PY -B -m unittest tests.test_record_views -v`; verify RED, then implement interfaces with note paths under `대화/<date>/`, generated markers and ownership hashes. Use UTC received time for grouping when original time is absent/ambiguous, label the basis. Asia/Seoul conversion must work on Windows; use installed zoneinfo data when available, otherwise a fixed +09:00 display fallback with explicit status for unsupported historical offsets.
- [ ] Run task tests and existing link edge cases; require PASS. Save checkpoint.

### Task 5: 네이티브 노트 그래프와 편집 자료 보존

**Files:** Create `obsidian_agent/note_graph.py`, `obsidian_agent/project_notes.py`, `tests/test_project_notes.py`; move graph functions from `services.py` retaining tests; update `tests/test_graph_search_regressions.py`, `tests/test_link_edge_cases.py` imports as needed.

**Interfaces:** Retain `resolve_wiki_link(link, source_title, notes) -> dict`, `build_note_graph(notes, include_unresolved=True) -> dict`. `ProjectNotes(vault: Path, project_id: str)` exposes `create_topic(title: str) -> dict`, `record_decision(text: str, sources: list[dict]) -> dict`, `update_links(note_path: str, targets: list[str], expected_hash: str) -> dict`. Each source is `{record_id, message_id}` resolved through Task 4.

- [ ] Write `test_topic_links_and_precise_sources`: topic→two conversations and decision→specific message links resolve; cross-session graph works; absent source message and ambiguous target are rejected. Target nodes must exist in the selected project.
- [ ] Write `test_manual_relations_survive_rebuild`: remove and rebuild index/generated views, then assert manual topic/decision/link files are byte-identical; stale edits fail and snapshot existing content; correct relation removal does not delete source records.
- [ ] Run `PY -B -m unittest tests.test_project_notes tests.test_graph_search_regressions tests.test_link_edge_cases -v`; verify meaningful RED then implement graph extraction and scoped topic/link editing. Preserve original relation data and existing vault-wide native link resolution behavior.
- [ ] Run the same suite; require PASS and save checkpoint. No entity DB or artificial inferred relation creation.

### Task 6: 사용자와 답변을 함께 전달하는 자동 복원

**Files:** Create `obsidian_agent/record_context.py`, `obsidian_agent/record_hooks.py`, `tests/test_record_context.py`, `tests/test_record_hooks.py`; modify `obsidian_agent/hook_pilot.py`, `pilot_hook.py`, `obsidian_agent/shared_work.py` as a narrow adapter/metadata extension.

**Interfaces:** `build_context(vault: Path, project_id: str, max_chars: int=8000) -> ContextResult`; `RecordHookAdapter(vault: Path).handle(raw: bytes, client: str) -> dict`; `mark_state_coverage(vault: Path, project_id: str, through_sequence: int, expected_work_hash: str) -> dict`. Coverage updates require a successful state update/hash and record no new semantic claims. WorkStore ownership and existing signatures remain valid.

- [ ] Write `test_new_chat_resume_and_restart`: register once; submit user/assistant events in session A; fresh adapter and session B automatically receive both roles and latest state; returning to A and using another configured client works with no new registration. New user input alone changes revision.
- [ ] Write `test_context_budget_and_stale_summary`: 8000-char maximum includes intact quote delimiters and provenance; a smaller configured client limit is honored; omitted records have retrieval IDs; state coverage lags visibly after failed summary update; no-ID repeated text is not silently dropped.
- [ ] Write `test_scope_stop_and_reinjection`: stopped/unregistered projects return no context or body logs; event stop_hook_active avoids loops; a forbidden transcript_path is never opened; known additionalContext fields are not parsed as user text; unsupported mixed-body payloads are marked uncertain, not silently claimed clean.
- [ ] Run `PY -B -m unittest tests.test_record_context tests.test_record_hooks -v`; verify RED then implement SessionStart/UserPromptSubmit/Stop mapping. Capture raw supported events, parse user/assistant fields, persist first, project second; failure to project preserves receipt and reports pending projection. Lifecycle-only events record coverage without invented messages.
- [ ] Keep the existing command entry point during migration. Introduce explicit new adapter config that reads the persistent registry; schema-1 pilot mode stays isolated until Task 8 switches it. Do not auto-register from arbitrary payload text or config merely being present.
- [ ] Run Task 1–6 suites and shared-work concurrency tests; require PASS. Record fresh state coverage only after successful summary update; otherwise include unprocessed records for the next AI. Save checkpoint.

### Task 7: 최소 MCP·CLI API와 프로젝트별 연결 설정

**Files:** Create `obsidian_agent/record_api.py`, `tests/test_record_api.py`; modify `server.py`, `obsidian_agent/cli.py`, `obsidian_agent/client_setup.py`, `tests/test_client_setup.py`.

**Interfaces:** New MCP tools `register_recording_project(project_root, project_name, clients)`, `set_project_recording(project_id, enabled, expected_revision)`, `get_recording_status(project_id)`, `list_recording_projects()`, `read_record(project_id, record_id)`, `list_records(project_id, after_sequence=0)`, `import_project_records(project_id, source_path, service)`, `rebuild_record_views(project_id)`, `create_project_topic(project_id, title)`, `record_project_decision(project_id, text, sources)`, `update_project_links(project_id, note_path, targets, expected_hash)`. Return JSON results from the above contracts; registration enabled state and client hook installation state are separate fields.

- [ ] Write `test_mcp_and_cli_share_contract`: MCP/CLI register, stop, status, raw lookup and graph edits return equivalent results/errors; stale revision and invalid source fail; no operation reports a saved message before a receipt exists.
- [ ] Write `test_connection_install_preserves_settings`: a generated project-specific hook configuration merges only this server's exact command entries, preserves unrelated settings, is idempotent and reversible. If installing hooks is unsupported, return not-connected instead of success. No global capture switch is introduced.
- [ ] Run `PY -B -m unittest tests.test_record_api tests.test_client_setup -v`; verify RED then implement the service facade and CLI `record-register`, `record-enable`, `record-status`, `record-list`, `record-read`, `record-import`, `record-rebuild`, `topic-create`, `decision-record`, `links-update` with UTF-8 JSON `--input` where arguments exist.
- [ ] Generate/setup project-local hook entries for connected Codex/Claude adapters and report installed versus verified state. Existing MCP-only clients may read records/context but are not labeled as automatic hook capture clients. Natural language requests route through the actual tool descriptions and client instructions.
- [ ] Run API tests and isolated MCP process round-trips; require PASS and save checkpoint. Keep legacy public APIs until Task 9 validates replacements.

### Task 8: 파일럿·가져오기 기록 전환과 되돌리기

**Files:** Create `obsidian_agent/record_migration.py`, `tests/test_record_migration.py`; update `record_api.py`, `cli.py` for explicit migration commands; retain old raw stores.

**Interfaces:** `preview_migration(vault: Path, project_name: str, project_root: str) -> dict` returns path/hash manifest and counts; `apply_migration(vault: Path, plan: dict) -> dict` validates exact observed hashes, creates local recovery snapshot, returns new IDs, mapping and verification report. Neither method scans unrelated projects. Migration is separate from normal recording append and preserves original receive times under legacy_ref.

- [ ] Write `test_preserves_raw_versions_and_legacy_ids`: synthetic events.sqlite3 and archive exports migrate byte-identically, old paths remain readable, migration twice does not duplicate, user edits and same-service revisions survive. Only explicitly selected archive items may be assigned to a project.
- [ ] Write `test_conflict_crash_and_rollback`: changed source manifest rejects apply; interrupted migration resumes without data loss; active DB snapshot is consistent; rollback preserves both legacy and newly received records and disables unsafe double-writing.
- [ ] Run `PY -B -m unittest tests.test_record_migration -v`; verify RED then implement read-only SQLite ingestion, SQLite backup snapshots, guarded new writes and stable legacy→new mapping. Entity relations are copied as preservation data, with only explicitly mapped project relations proposed for Markdown conversion. Never DROP legacy tables.
- [ ] Run synthetic migration with live incoming events stopped at a recorded boundary and restarted only after verification. Require hash/count/source-link agreement and readable rollback snapshot. Save checkpoint.

### Task 9: 폐기 기능과 중복 코드 정리

**Files:** Modify `server.py`, `cli.py`, `index.py`, `services.py`, `workflows.py`; remove runtime dependencies on `knowledge.py`, `extraction.py`, `context_bundle.py`, `organization.py`, `refactoring.py` after replacement. Update `README.md`, `CLAUDE.md`, `GEMINI.md`, `docs/agent-workflow.md`, `docs/shared-work-clients.md`, `docs/conversation-archive.md`, `docs/legacy-note-tools.md`. Inventory `.agents/`, `.antigravity/`, `harness_skills/`, `review/` before selective cleanup.

**Interfaces:** Public registry equals Task 7 tools plus native note read/search/graph/diagnostics/status and existing shared-work init/read/list/begin/checkpoint/handoff/update-context. Drop entity tools, proposal extraction, share-draft/review/export, generic inbox/review queue, duplicate project-state writes, generic note mutation/move/merge. Keep note snapshots/audit internals for safe writes and recovery.

- [ ] Write `tests/test_public_surface.py::test_only_supported_surface` that enumerates actual MCP tools/resources/prompts and CLI help; assert required new tools exist and obsolete entity/share/inbox/merge names are absent.
- [ ] Write `test_index_without_entity_tables`: a new index creates only search/graph cache schema; startup/status/search/rebuild succeeds without entities, relations or note_entities tables. Existing legacy DB tables remain untouched.
- [ ] Run these tests to verify RED; then remove obsolete registrations/imports/CLI routes, schema creation and cleanup references. Split remaining server responsibilities into the already defined service modules; do not keep no-op compatibility tools.
- [ ] Reclassify old tests: move applicable safety/import/graph/ownership assertions to surviving APIs before removing tests solely for deleted capabilities. Preserve dated verification reports. Remove historical instructions only from active entrypoints; clearly label retained history.
- [ ] Run `PY -B -m unittest discover -s tests -v`, `git diff --check`, and `rg -n 'knowledge|extraction|context_bundle|note_entities' server.py obsidian_agent` to inspect every remaining reference; no runtime dependency may remain except explicit legacy migration. Save checkpoint.

### Task 10: 실제 연속성 검증과 인계

**Files:** Create `examples/recording_demo.py`, `tests/test_recording_end_to_end.py`, `docs/recording.md`; update README links and implementation status. Store fresh test evidence in a dedicated output directory, not in source records.

**Interfaces:** `PY -B examples/recording_demo.py --output-dir <new-dir>` creates only a new synthetic vault and report; rejects existing directory and never reads live vault settings. Report separates storage, projection, graph, context, migration, real client hook and Obsidian UI verification.

- [ ] Write `test_one_registration_multiple_chats`: separate Python processes register once and exchange events through the real hook entry point; new chat, returning chat, client switch and restart all save and restore; unrelated project and stopped interval remain absent; manual relations survive regeneration.
- [ ] Run RED then implement the end-to-end fixture/demo with distinct synthetic marker per user/assistant/session. Read every original back and compare hashes; verify graph targets and exact message references.
- [ ] Run the full suite once after final code changes, run the fresh demo and inspect generated notes. Require all intended tests PASS and no swallowed errors. Tests of removed capabilities are not counted as new coverage.
- [ ] For the already authorized pilot only, preview migration and installation, inspect concrete changes, then apply within available filesystem permissions. Use installed client capabilities to test fresh/start/resume/input/stop; inspect hook receipt and actual context output separately from AI claims. If native app access is unavailable, report that verification as unverified and keep automatic activation success claims limited.
- [ ] Open generated project and conversation notes in Obsidian where available; verify graph and message navigation. Otherwise preserve fixtures and explicitly leave UI acceptance incomplete. Do not substitute a passing parser test for visual verification.
- [ ] Update docs with actual supported clients/events, first captured interval, known omissions, local preservation versus separate backup, and rollback instructions. Report unfinished external-backup phase without treating it as completed. Save final checkpoint and review full diff.

## 요구사항과 작업 대응

프로젝트 선택과 영구 등록은 Tasks 1·7, 원문 보존과 수동 가져오기는 Tasks 2·3, 대화 노트와 그래프는 Tasks 4·5에서 다룬다. 자동 저장과 새 채팅·기존 채팅의 맥락 복원은 Task 6, 실제 프로세스 검증은 Task 10이다. 기존 데이터 전환은 Task 8, 기능 축소는 Task 9에서 처리한다. 별도 위치 백업·복구 시험의 구현은 후속 범위이며, 상태 구분과 복구에 필요한 자료 보존은 Tasks 2·5·7·8에 포함한다.
