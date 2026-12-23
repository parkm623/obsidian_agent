# 원문 보관과 조회 도구

[사용 안내](README.md) · [자동 저장 점검](#자동-저장-상태와-누락-확인) · [대화 탐색](#대화-탐색) · [그룹과 검색](project-groups.md) · [테스트](#검증과-전환)

## 핵심 도구

| 목적 | 도구 |
| --- | --- |
| 프로젝트의 현재 기록 방식 확인 | `get_project_recording_guide` |
| MCP Chat 신규 등록 / 기존 프로젝트 설정 | `register_chat_project`, `configure_project_chat` |
| 서비스 연결 / 프로젝트 자동 식별 및 첫 질문 조회 | `select_recording_source`, `resolve_recording_project` |
| ZIP 없는 과거 대화 텍스트 보존 / 수집 범위 | `import_chat_history`, `list_imported_chat_history` |
| MCP Chat 입력 저장·맥락 조회 / 답변 저장 | `sync_project_chat`, `save_project_reply` |
| 프로젝트 선택·중지·재개 | `register_recording_project`, `set_project_recording` |
| 저장 상태와 등록 목록 | `get_recording_status`, `list_recording_projects` |
| 채팅별 자동 저장 상태·누락 대조·상태 노트 | `get_capture_status`, `verify_chat_capture`, `record_capture_review`, `refresh_capture_note` |
| 원문 읽기·명시적 가져오기 | `list_records`, `read_record`, `import_project_records` |
| 대화 목록·원본 채팅 구분·이어 읽기·일반 Markdown 내보내기 | `list_project_conversations`, `list_source_conversations`, `read_project_conversation`, `export_project_conversations` |
| Claude 내보내기 미리보기·선택 가져오기 | `preview_claude_export`, `import_selected_claude_records` |
| 노트 재생성·맥락 복원 | `rebuild_record_views`, `get_recording_context` |
| 명시적 요청에 한한 기존 메모 편집 | `create_project_topic`, `record_project_decision`, `update_project_links` |
| 검색·네이티브 그래프 | `search_notes`, `read_note`, `get_note_graph`, `find_missing_links`, `find_orphan_notes` |
| 이전 작업 상태 호환 (자동 호출 안 함) | `get_work_context`, `begin_work`, `checkpoint_work`, `handoff_work`, `update_work_context`, `mark_project_context` |
| 기존 파일럿 전환 | `preview_record_migration`, `apply_record_migration` |

CLI에서는 `python server.py record-register --input project.json`처럼 UTF-8 JSON 파일로 인자를 전달합니다. 전체 명령은 `python server.py --help`에서 확인합니다. [사용 안내](recording.md) · [AI 작업 규칙](agent-workflow.md).

작업 폴더를 등록할 때는 `project_root`, `project_name`, `clients`를 지정합니다. 폴더 없는 채팅은 `project_name`과 실제 `service`를 전달합니다. `service`를 생략하면 이전 버전과의 호환을 위해 `claude`를 사용합니다. 채팅 전용 등록은 Code 훅을 설치하지 않습니다.

## 자동 저장 상태와 누락 확인

“1번 프로젝트의 자동 저장 상태를 확인해 줘”라고 요청하면 마지막 저장 시각과 대기 이벤트, 원문 대조 전 문답, 본문 미수신, 첨부 전용 발화, 노트 반영 상태를 원본 채팅별로 확인할 수 있습니다. 하나의 노트에 연결된 채팅도 따로 집계합니다. 등록된 프로젝트 하나를 대상으로 하므로 그룹으로 한정한 질문에는 사용하지 않습니다.

| 요청 | MCP | CLI |
|---|---|---|
| 등록된 프로젝트의 수신 기록과 대기열 점검 | `get_capture_status(project_id)` | `capture-status` |
| 실제로 확인한 발화 구간과 대조 | `verify_chat_capture(project_id, source_conversation_id, chat_id, messages)` | `capture-verify` |
| 원본에서 확인한 대조 결과를 자동 점검에 반영 | `record_capture_review(project_id, source_conversation_id, evidence)` | `capture-review` |
| Obsidian에 점검 결과를 생성하거나 갱신 | `refresh_capture_note(project_id)` | `capture-note` |

`capture-status`와 `capture-verify`는 읽기 전용입니다. 사용자가 요청한 경우 `capture-review`로 대조 결과를 등록합니다. 대조가 끝난 발화에는 ‘원본 대조’, 실제 최종 답변이 0자였던 항목에는 ‘빈 답변 확인’과 건수가 표시됩니다. 다른 누락이나 노트 충돌은 계속 표시합니다.

`capture-note`는 요청한 시점의 결과를 **저장 상태/프로젝트명.md**에 기록합니다. 표에는 이미 발급된 고정 번호를 쓰며, 번호가 없으면 채팅 ID 앞부분을 표시합니다. 자동 생성 영역을 직접 편집한 경우 덮어쓰기를 중단하며 아래의 ‘내 메모’는 보존합니다. 상태 노트와 대조 기록은 프로젝트 ZIP과 그룹·번호 백업에서 제외됩니다.

| 표시 | 판단 근거 |
|---|---|
| 수신분 저장 | 수신한 발화와 생성된 노트를 확인했습니다. 전체 서비스 기록과 첨부 원본은 별도 확인이 필요합니다. |
| 반영 대기 | 아직 저장하지 않은 이벤트, 이미 저장하고 대기열에 남은 재처리 항목, 노트 갱신 대기를 나눠 표시합니다. |
| 대조 전 | 전달받은 본문 또는 연속성을 확인하지 못한 발췌가 있습니다. |
| 점검 필요 | 본문 미수신, 노트 충돌, 읽을 수 없는 대기 파일, 원문 손상 등 근거가 있는 항목을 표시합니다. |

마지막 수신 이후 시간이 지났거나 마지막 발화가 질문이라는 이유로 누락을 판정하지 않습니다. `missing_details`에 본문을 받지 못한 이벤트의 역할·사유·기록 ID가 있습니다. 실제 유실 여부는 원본과 대조해야 합니다. [대조 방법과 재처리 기준](daily-chat.md#저장-상태와-원문-대조)을 참고하세요.

## 대화 탐색

| 작업 | MCP | CLI |
|---|---|---|
| 연결된 대화를 묶어서 찾기 | `list_project_conversations(project_id, view="compact")` | `conversation-list` |
| 이어쓰기 전의 채팅을 각각 확인하기 | `list_source_conversations(project_id)` | `conversation-sources` |
| 원문을 나눠 읽기 | `read_project_conversation(project_id, conversation_id, view="compact")` | `conversation-read` |

`compact` 목록에는 대화 ID, 제목, 서비스, 메시지 수, 최근 수집 시각, 원문 대조 전 문답 수, 누락 본문 수가 있습니다. 상세 조회에서는 대화 정보만 줄이고 메시지와 `next_cursor`를 유지합니다. 다음 페이지는 같은 대화 ID와 반환된 커서를 사용합니다. 노트 경로와 수신 기록 ID를 확인하려면 `view="full"`을 사용합니다. 목록과 상세 조회 모두 옵션을 생략하면 기존 전체 형식을 반환합니다.

원본 채팅 목록은 명시적으로 이어 붙인 채팅도 프로젝트 안에서 각각의 `source_conversation_id`로 표시합니다. 이 ID는 채팅 식별용입니다. 기존 `read_project_conversation`은 연결된 채팅 중 어느 ID를 넘겨도 연결된 대화 전체를 읽습니다. 세 조회 도구는 저장된 원문을 검증하며 노트를 다시 생성하지 않습니다.

`export_project_conversations`는 새 폴더에 `index.md`와 상대 링크를 사용하는 대화 Markdown을 만듭니다. Obsidian 플러그인 없이도 읽을 수 있습니다. 기존 MCP 서버는 코드 변경 후 재연결해야 새 도구와 지침을 사용합니다.

## Obsidian에서 읽기와 그래프

```text
projects/<프로젝트>/
  프로젝트.md             제목·AI·수집 시각으로 찾는 대화 목록
  대화/<대화 제목>.md      사용자와 AI의 발화를 순서대로 표시
  이전 자료/목록.md         옛 정리·날짜 주소·작업 현황 보관 목록
  .obsidian_agent/records/
    raw/<sha256>.json     변경하지 않는 수집 원문
    receipts/<ID>.json    수집 시각·클라이언트·세션·역할·수집 범위
    views.json            생성 기록과 메시지 참조
    index.sqlite3         재생성 가능한 조회 인덱스
```

같은 대화는 날짜가 바뀌어도 같은 노트에 추가합니다. 제목을 받지 못하면 첫 사용자 발화로 표시하며, 그것도 없으면 ‘제목 없는 대화’로 표시합니다. 같은 제목이어도 다른 대화는 합치지 않습니다. Windows에서 [Claude 제목 자동 연결](mcp-chat.md)을 켜면 질문과 시각을 대조한 뒤 `연결 대기` 노트를 실제 제목으로 `대화` 폴더에 옮기고 주소를 표시합니다. 본문의 JSON·해시는 내부 기록으로 옮기고, 코드는 코드 블록으로 읽을 수 있습니다. 빈 사용자 입력은 ‘본문을 확보하지 못했습니다’로 표시합니다.

기본 그래프 `tag:#record-map`에서 프로젝트와 대화를 연결합니다. 대화 안에 인용된 위키 링크는 그래프 관계로 만들지 않습니다. 명시적인 노트 정리 후에는 옛 날짜·코드 주소 안내와 주제·결정·작업 현황이 `이전 자료`에 모입니다. 현재 대화만 보려면 그래프에서 `-path:"이전 자료"`를 추가합니다. 노트 이동 전 사본과 주소 대응표는 내부에 보존하며, 원문에 인용된 옛 경로는 고치지 않습니다. 기존 자료는 기본 AI 인계에 포함하지 않습니다.

`프로젝트.md`의 생성 영역 밖 메모는 직접 편집할 수 있습니다. 대화 목록만 자동 갱신합니다. `내 메모`는 재생성 때 유지하고, 생성 영역의 직접 수정은 충돌로 보고해 덮어쓰지 않습니다.

`manual-fragments`에는 내용이 서로 다른 수동 메모를 보관합니다. 충돌이나 중단으로 생긴 전체 사본은 `manual-backups`에 남깁니다. [충돌과 복구 방법](recording.md#충돌과-로컬-복구-자료)을 참고하세요.

## 보존 범위

- Code 훅은 활성화 이후 실제 수신된 사용자 입력·마지막 AI 답변·라이프사이클 이벤트를 보존합니다. MCP Chat은 AI가 전달한 사용자 입력·출력 예정 답변·다음 입력에서 보완한 이전 답변을 보존합니다.
- 중간 답변·도구 로그·첨부 바이너리·활성화 이전 대화·중지 기간의 대화를 완전 수집했다고 표시하지 않습니다.
- ChatGPT의 프로젝트별 JSON export와 Claude의 선택 대화 JSON/ZIP을 명시적으로 가져올 수 있습니다. Claude는 미리보기 후 대화 ID를 지정하며 선택한 객체의 원본 바이트와 출처만 보존합니다. [Claude 선택 가져오기](claude-export.md)
- 새 PC에 복원하는 대상은 수신한 원문과 백업에 포함된 설정입니다. 서비스의 채팅방을 다시 만들거나 기존 작업 폴더를 되돌리지는 않습니다.
- 로컬 보존과 **별도 위치 백업·복구 시험**은 구분합니다. [Drive 백업 절차](google-drive-backup.md)로 검증 근거를 등록하면 상태 조회에 마지막 검증 스냅샷·이후 수집분·예약 기동·예약 업로드 확인을 각각 표시합니다.
- 승인된 Drive 기본 정책이 있는 볼트에서는 “이 프로젝트를 Obsidian 기록 대상으로 등록해줘” 한 번으로 기존 Drive 예약 백업 대상에도 편입됩니다. 별도 재요청이나 프로젝트별 예약 생성은 필요 없습니다. 최초 백업은 다음 예약 실행에 수행하며, 등록 자체를 업로드·복구 완료로 표시하지 않습니다. 프로젝트 기록을 중지하면 해당 프로젝트의 예약 백업도 멈춥니다.
- AI 답변은 발언 기록입니다. 사용자 확인이나 실제 수행을 증명하지 않습니다.
- Codex의 다음 질문 추천 요청·연결된 답변 및 예약 실행 메시지는 원문을 보존하고 대화 노트에 자동 생성으로 표시합니다. 기본 AI 맥락과 새 결정의 출처에서는 제외합니다. 분류는 알려진 앱 문구와 같은 세션/턴에 따른 추정이며, 인증된 작성자 판정이 아닙니다. 일반 JSON이나 인용된 예시를 일괄 제외하지 않습니다.
- `read_record`와 `list_records`의 `message_classification`은 조회 시 계산한 별도 메타데이터입니다. 원문 receipt와 그 `receipt_sha256`에는 포함되지 않습니다.

## 검증과 전환

```powershell
python -B -m unittest discover -s tests
python -B examples/recording_demo.py --output-dir C:/path/to/new-synthetic-recording
```

데모는 새 가상 vault만 만들며 실제 계정·과거 전사 파일을 읽지 않습니다. 기존 파일럿은 원문 해시와 수집 목록을 비교한 뒤 새 저장소로 전환하고 이전 DB를 보존합니다. 제거된 코드와 해당 API만 검사하던 테스트는 `review/retired-code`에 참고용 텍스트로 보관했습니다. 현재 런타임에는 로드되지 않습니다.

[프로젝트 기준](project-direction.md) · [대화 보관소 설계](superpowers/specs/2026-11-05-conversation-vault-design.md) · [이전 전환 기록](superpowers/plans/record-graph-progress.md)
