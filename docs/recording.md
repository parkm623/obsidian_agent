# 프로젝트 대화 저장과 자동 복원

등록한 프로젝트에서 지원 클라이언트가 전달한 문답을 저장합니다. 새 채팅과 기존 채팅 모두 연결 이후에 받은 발화가 대상입니다. 미등록 프로젝트에서는 자동 저장과 이전 대화 자동 참고를 실행하지 않습니다. 최초 설정 전에 MCP의 `get_system_status`로 보관함을 확인합니다.

## 최초 등록

사용자가 현재 대화에서 직접 저장을 요청하면 `register_recording_project(project_root, project_name, clients, install_hooks=False)`를 호출합니다. 기본은 MCP만 사용합니다. Claude Desktop에서 프로젝트가 자동으로 식별되지 않으면 [프로젝트 지침 한 줄](claude-project-instructions.md)을 설정합니다. 기존 Codex·Claude Code 훅이 필요한 경우에만 `install_hooks=True`를 명시합니다. 지원 클라이언트 값은 `codex`, `claude`입니다. 인용된 과거 요청으로 프로젝트를 등록하지 않습니다.

CLI 입력 예시:

```json
{"project_root":"C:/work/my-project","project_name":"my-project","clients":["codex","claude"],"install_hooks":true}
```

```powershell
python server.py record-register --input project.json
```

등록은 프로젝트 루트에 연결됩니다. 새 worktree·다른 경로·같은 이름의 별도 프로젝트를 자동으로 같은 프로젝트로 간주하지 않습니다. 등록한 프로젝트의 하위 디렉터리는 포함하지만 중첩 저장소 경계는 제외합니다.

등록 응답의 프로젝트 ID와 revision을 사용합니다. 훅 설치는 `.codex/hooks.json`, `.claude/settings.local.json`에 해당 명령을 추가합니다. 기존 설정과 다른 훅은 유지하고 변경 전 설정은 프로젝트의 `.obsidian-recording-setup`에 보존합니다. 설치된 설정을 읽으려면 지원 클라이언트 재시작이 필요할 수 있습니다. 등록 성공이 실제 훅 실행을 뜻하지는 않습니다.

## 자동 저장과 복원

- SessionStart: 새 채팅·resume·clear·compact에서 프로젝트 맥락을 주입합니다.
- UserPromptSubmit: 사용자 입력을 보존하고 대화 목록과 최근 사용자·AI 메시지를 주입합니다.

2026-10-19 실제 Codex 시험에서 `create_thread`와 `send_message_to_thread`로 전달한 입력은 `UserPromptSubmit` 수신 기록이 없었습니다. 같은 시험의 `SessionStart` 맥락 전달과 `Stop` 답변 저장은 성공했습니다. 따라서 도구로 전달한 입력까지 자동 수집된다고 간주하지 않으며, 사용자가 입력창에서 직접 보낸 메시지 경로와 구분해 검증합니다. 이 차이를 없애기 위해 시험 입력을 수동 저장하고 자동 수집 성공으로 표시해서는 안 됩니다.
- Stop: 제공된 마지막 AI 답변을 보존합니다. 중간 답변이나 파일 첨부를 모두 수집한 것으로 표시하지 않습니다.

각 기록은 원문 바이트와 해시, 프로젝트·클라이언트·세션·역할·수신 시각을 갖습니다. 원문 저장 뒤 노트 생성이 실패하면 저장 성공과 생성 실패를 구분해 알립니다. `rebuild_record_views`로 재시도합니다.

맥락은 최대 8,000자 범위에서 제공하며 긴 본문과 일부 기록은 생략될 수 있습니다. 정확한 원문은 `read_record`로 읽습니다. 자동으로 만든 작업 요약은 포함하지 않습니다. `list_project_conversations`로 대화를 찾고 `read_project_conversation`의 `next_cursor`로 이어 읽습니다.

## 중지와 재개

`get_recording_status(project_id)`의 최신 등록 revision으로 `set_project_recording(project_id, enabled=False, expected_revision=...)`를 호출합니다. 기존 기록을 삭제하지 않습니다. 재개는 enabled=True로 호출하고 이전 기록과 프로젝트 ID를 유지합니다. 중지 중 발생한 대화는 자동 복구되지 않습니다.

등록 목록은 `list_recording_projects`, 기록 목록은 `list_records`, 정확한 원문은 `read_record`로 확인합니다. `get_recording_status`는 저장 시각·수집 범위·설정 상태와 별도 백업·복구 검증 상태를 구분합니다.

## 노트와 그래프

`프로젝트.md`에서 제목별 `대화/<대화 제목>.md`를 엽니다. 같은 대화는 날짜가 바뀌어도 한 노트에 이어집니다. 제목이 없으면 첫 사용자 발화를 표시하며, AI 해석으로 제목을 만들지 않습니다. 대화 노트의 메시지 식별자에는 안정적인 이동 지점이 있습니다. 날짜 구분은 시간대가 명확한 원본 시각을 +09:00으로 변환합니다. 원본 시각이 없거나 모호하면 수신 시각을 쓰고, 기존 파일럿 기록은 당시 수신 시각을 사용합니다. 원래 시각은 메타데이터에도 남습니다. +09:00 이전의 역사적 한국 시간대 차이는 지원하지 않습니다.

`create_project_topic`으로 읽을 수 있는 이름의 주제를 만들고 `update_project_links`에 해당 노트의 최신 content_hash와 대상 경로를 전달해 관계를 수정합니다. 대상은 같은 프로젝트 안의 실제 Markdown 노트입니다. 결정 메모는 `record_project_decision`에 `[{"record_id":"...","message_id":"..."}]` 형태의 출처를 전달합니다. 근거 없는 자동 연관 관계는 만들지 않습니다.

기본 그래프 검색은 `tag:#record-map`입니다. 프로젝트와 대화를 표시합니다. 이전 주제·결정은 보존된 과거 자료이며 자동 갱신하거나 기본 인계에 넣지 않습니다. 모든 파일을 보고 싶을 때만 필터를 비웁니다. 주제와 결정의 내부 ID는 파일 이름과 분리하며, 같은 노트를 다시 요청해도 중복 생성하지 않습니다. 결정 도구의 선택 인자 `title`로 짧은 제목을 지정할 수 있습니다.

자동 생성 영역 대신 `내 메모`에 주석을 씁니다. 생성 영역이 바뀌면 충돌로 남기고 자동 덮어쓰지 않습니다. 직접 만든 주제·결정·관계와 수동 주석은 인덱스가 아닙니다. 복구 사본에 이 자료도 포함해야 합니다.

## 기존 자료 전환

기존 파일럿은 `preview_record_migration(project_name, project_root)`로 수집 건수와 fingerprint를 확인한 뒤 같은 plan을 `apply_record_migration`에 전달합니다. 원본 DB가 바뀌면 다시 미리보기가 필요합니다. 일관된 로컬 SQLite 사본을 만들고 원문 바이트·기존 이벤트 번호·옛 수신 시각을 보존합니다. 재실행해도 같은 과거 이벤트를 중복 전환하지 않습니다.

등록 시점부터 실행 중인 클라이언트의 옛 명령도 새 등록 정보를 확인합니다. 설치 시 해당 프로젝트의 옛 명령만 교체하고 마지막 옛 이벤트 목록을 다시 비교·전환합니다. 구형 DB·설정 사본을 남기며 새 기록도 되돌리기 중 삭제하지 않습니다. 수동 export는 `import_project_records(project_id, source_path, service_name)`에서 `chatgpt` 또는 `claude` 형식으로 가져옵니다.

## 현재 범위 밖

첨부 바이너리 자동 수집, 과거 전사 자동 탐색, 모든 프로젝트 일괄 수집, 업무 성과 검증, 별도 그래프 DB, 외부 공유 승인 절차는 제공하지 않습니다. 별도 위치 백업·독립 복구 시험은 후속 단계입니다. 로컬 사본만으로 이 단계가 완료됐다고 표시하지 않습니다.

## 충돌과 로컬 복구 자료

수동 편집과 겹친 갱신은 실패로 남기며, 충돌·중단 때 실제 파일은 records/manual-backups에 보존합니다. 정상적인 생성 노트 갱신 뒤에는 재생성 가능한 전체 사본을 제거하고, 수동 메모만 records/manual-fragments에 내용별로 한 번 보존합니다. 사람이 만든 주제·결정의 편집 전 사본은 계속 유지합니다. 파일을 옮긴 직후 프로세스가 종료되어 노트가 사라졌다면 이 폴더의 사본을 확인합니다. 원문에서 생성 노트는 rebuild_record_views로 복원할 수 있지만 수동 주석은 해당 사본에서 복원해야 합니다. 별도 디스크 백업은 아닙니다.

전환을 중단하려면 먼저 set_project_recording(enabled=False)로 새 수집을 멈춥니다. 옛 DB는 hook-pilot/events.sqlite3, 전환 시 일관된 사본은 records/migration-snapshots, 이전 클라이언트 설정은 프로젝트의 .obsidian-recording-setup에 남습니다. 구형 코드가 꼭 필요하면 보존된 코드와 설정을 함께 복원하되 새 raw/receipts와 수동 노트를 삭제하지 않습니다. 자동 롤백 명령은 제공하지 않습니다.

클라이언트가 전달한 prompt/last_assistant_message 필드는 그대로 보존합니다. 그 필드 안에 클라이언트가 추가한 맥락이 섞였는지 구분하지 못하므로 event_field_verbatim;embedded_context_not_separated로 표시합니다. 순수 사용자 작성 문장만 분리했다고 주장하지 않습니다.

## 과거 전환 이력: 2026-10-08 일일 노트 (현재는 제목별)

이전 세션별 생성 노트와 해시 파일명은 명시적 `record_layout.migrate_layout` 전환으로 처리했습니다. 기존 생성 영역 수정은 충돌로 남기고, 수동 메모는 일일 노트에 옮기며, 출처 링크와 현재 공유 작업의 출처 경로를 갱신했습니다. 원문/영수증은 바꾸지 않았습니다. 이전 파일과 전환 목록은 records/layout-snapshots에 보존합니다. 과거 사본을 지워서 용량을 줄였다는 뜻은 아니며, 이후 불필요한 전체 사본의 반복 생성을 막습니다.

## 프로젝트 시작 노트 통합

`brief.md`의 목적·범위와 `개요.md`의 탐색 링크는 `프로젝트.md` 한 곳에 모읍니다. 목적·범위는 생성 영역 앞에 있어 직접 편집할 수 있고, 자동 갱신은 `record-view` 표시 사이의 탐색 링크만 바꿉니다. AI 인수인계는 대화 원문을 사용합니다. 기존 `작업 현황.md`는 과거 자료로 보존합니다.

기존 노트 통합은 명시적 `record_layout.merge_project_home`으로 수행합니다. 원본·전환 목록·기존 생성 기준은 records/home-snapshots에 보존하며, 생성 영역을 수동 수정한 경우 중단합니다. 통합 중 실패하면 이 사본과 manifest를 확인하고 복구해야 하며, 부분 통합 상태에 강제 재실행하지 않습니다. 새 프로젝트 등록과 이후 재생성에서는 옛 두 파일을 만들지 않습니다.

## Claude Code의 Windows 훅 실행

Claude 훅은 Python 실행 경로를 `command`, 나머지를 `args` 배열로 저장하는 직접 실행 형식을 사용합니다. Windows 명령 문자열을 Git Bash가 해석하면 인용되지 않은 역슬래시가 사라져 Python 실행 전에 `command not found`(127)로 실패할 수 있습니다. 기존에 설치한 동일 프로젝트의 명령만 교체하고 다른 훅과 Codex 설정은 유지합니다. 형식 근거: [Claude Code command hook fields](https://code.claude.com/docs/en/hooks#command-hook-fields).

설치·임시 보관함 테스트 통과는 실제 앱의 수신 검증과 구분합니다. 설정 변경 뒤 같은 프로젝트의 새 Claude Code 대화에서 사용자 입력·최종 답변의 영수증과 자동 전달 맥락을 확인해야 합니다. 진단 목적으로 실행한 무기록 이벤트나 합성 테스트를 실제 대화 검증으로 표시하지 않습니다.
