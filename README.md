# Obsidian Records

선택한 프로젝트의 사용자 질문과 AI 답변을 대화 제목별로 보존합니다. 사람은 Obsidian에서 읽고, 다른 AI는 같은 대화 원문을 이어 읽습니다.

**2026-11-05 대화 보관소:** 자동 해석·주제·결정·현재 상태 정리는 하지 않습니다. 해석은 사용자가 별도로 요청할 때만 수행합니다. [현재 제품 기준](docs/project-direction.md) · [설계](docs/superpowers/specs/2026-11-05-conversation-vault-design.md).

## 사용 흐름

1. 프로젝트에서 **“이 프로젝트 옵시디언에 백업해줘”**라고 요청합니다.
2. Claude Chat 신규 프로젝트는 `register_chat_project(project_name)`로 로컬 폴더·export ZIP 없이 등록합니다. 기존 등록은 `configure_project_chat(project_id)`를 사용합니다. 반환된 지침을 Claude 프로젝트 지침에 한 번 넣어야 새 대화에도 적용됩니다. MCP 자체는 Claude 프로젝트 설정을 변경하지 못합니다.
3. 일별 저장을 설정한 프로젝트에서는 한국 시간으로 그날 첫 질문을 받을 때 그 채팅에 연결된 노트를 읽습니다. “맥락 확인해줘”라고 하면 다시 읽습니다. 새 질문과 답변은 밤에 같은 노트에 반영하며 “지금 저장해줘”로 앞당길 수 있습니다. [일별 수집과 맥락 조회](docs/daily-chat.md)
4. **“이 프로젝트 저장 중지해줘”**는 새 수집과 자동 맥락 주입을 중지합니다. 기존 기록은 남습니다.

미등록 프로젝트는 기본 비활성입니다. 기존 Codex·Claude Code 훅은 지원 이벤트를 수집하는 별도 경로입니다. MCP Chat은 도구에 실제 전달된 내용만 저장하며, 프로젝트 지침 적용과 실제 도구 호출 확인을 구분합니다.

Claude Desktop의 대화 연결과 제목 동기화는 [MCP 대화 기록 안내](docs/mcp-chat.md)를 따릅니다.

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

같은 대화는 날짜가 바뀌어도 같은 노트에 추가합니다. 제목을 받지 못하면 첫 사용자 발화로 표시하며, 그것도 없으면 ‘제목 없는 대화’로 표시합니다. 같은 제목이어도 다른 대화는 합치지 않습니다. 뒤늦은 제목·주소를 받아도 기존 경로를 유지합니다. 본문의 JSON·해시는 내부 기록으로 옮기고, 코드는 코드 블록으로 읽을 수 있습니다. 빈 사용자 입력은 ‘본문을 확보하지 못했습니다’로 표시합니다.

기본 그래프 `tag:#record-map`에서 프로젝트와 대화를 연결합니다. 대화 안에 인용된 위키 링크는 그래프 관계로 만들지 않습니다. 명시적인 노트 정리 후에는 옛 날짜·코드 주소 안내와 주제·결정·작업 현황이 `이전 자료`에 모입니다. 현재 대화만 보려면 그래프에서 `-path:"이전 자료"`를 추가합니다. 노트 이동 전 사본과 주소 대응표는 내부에 보존하며, 원문에 인용된 옛 경로는 고치지 않습니다. 기존 자료는 기본 AI 인계에 포함하지 않습니다.

`프로젝트.md`의 생성 영역 밖 메모는 직접 편집할 수 있습니다. 대화 목록만 자동 갱신합니다. `내 메모`는 재생성 때 유지하고, 생성 영역의 직접 수정은 충돌로 보고해 덮어쓰지 않습니다.

원문은 요약과 분리합니다. 생성 영역을 직접 수정하면 덮어쓰지 않고 충돌을 알리며, `내 메모` 영역은 재생성 때 유지합니다. 자동 생성 부분의 전체 사본을 매번 쌓지 않습니다. `manual-fragments`에는 서로 다른 수동 메모만 저장하며 충돌·중단 때의 전체 사본은 `manual-backups`에 남깁니다. 사람이 만든 주제·결정·연결은 별도 보존 대상입니다. 업무 사례 작성이나 성과 판정 기능은 제공하지 않습니다.

## 보존 범위

- Code 훅은 활성화 이후 실제 수신된 사용자 입력·마지막 AI 답변·라이프사이클 이벤트를 보존합니다. MCP Chat은 AI가 전달한 사용자 입력·출력 예정 답변·다음 입력에서 보완한 이전 답변을 보존합니다.
- 중간 답변·도구 로그·첨부 바이너리·활성화 이전 대화·중지 기간의 대화를 완전 수집했다고 표시하지 않습니다.
- ChatGPT의 프로젝트별 JSON export와 Claude의 선택 대화 JSON/ZIP을 명시적으로 가져올 수 있습니다. Claude는 미리보기 후 대화 ID를 지정하며 선택한 객체의 원본 바이트와 출처만 보존합니다. [Claude 선택 가져오기](docs/claude-export.md)
- **복원은 저장된 기록에서 AI 맥락을 다시 구성하는 기능입니다.** 클라우드 채팅방 복구나 기존 파일의 자동 롤백은 아닙니다.
- 로컬 보존과 **별도 위치 백업·복구 시험**은 구분합니다. [Drive 백업 절차](docs/google-drive-backup.md)로 검증 근거를 등록하면 상태 조회에 마지막 검증 스냅샷·이후 수집분·예약 기동·예약 업로드 확인을 각각 표시합니다.
- 승인된 Drive 기본 정책이 있는 볼트에서는 “이 프로젝트를 Obsidian 기록 대상으로 등록해줘” 한 번으로 기존 Drive 예약 백업 대상에도 편입됩니다. 별도 재요청이나 프로젝트별 예약 생성은 필요 없습니다. 최초 백업은 다음 예약 실행에 수행하며, 등록 자체를 업로드·복구 완료로 표시하지 않습니다. 프로젝트 기록을 중지하면 해당 프로젝트의 예약 백업도 멈춥니다.
- AI 답변은 발언 기록입니다. 사용자 확인이나 실제 수행을 증명하지 않습니다.
- Codex의 다음 질문 추천 요청·연결된 답변 및 예약 실행 메시지는 원문을 보존하고 대화 노트에 자동 생성으로 표시합니다. 기본 AI 맥락과 새 결정의 출처에서는 제외합니다. 분류는 알려진 앱 문구와 같은 세션/턴에 따른 추정이며, 인증된 작성자 판정이 아닙니다. 일반 JSON이나 인용된 예시를 일괄 제외하지 않습니다.
- `read_record`와 `list_records`의 `message_classification`은 조회 시 계산한 별도 메타데이터입니다. 원문 receipt와 그 `receipt_sha256`에는 포함되지 않습니다.

## 설치

Python 3.11 이상과 기존 `requirements.txt` 의존성이 필요합니다. `obsidian_agent.toml`의 `vault_path`를 이미 존재하는 vault에 맞춥니다. 각 클라이언트의 `OBSIDIAN_AGENT_CONFIG`는 같은 설정 파일을 사용합니다.

```powershell
pip install -r requirements.txt
python server.py
```

MCP로 연결한 뒤 `get_system_status`에서 실제 vault를 확인합니다. Code 프로젝트 등록은 root·project_name·clients를 받고, Claude Chat 전용 등록은 project_name만 받습니다. Chat 전용 등록에는 Code 훅을 설치하지 않습니다. 과거 대화 export 가져오기는 앞으로의 저장과 별개입니다.

## 핵심 도구

| 목적 | 도구 |
| --- | --- |
| 프로젝트의 현재 기록 방식 확인 | `get_project_recording_guide` |
| MCP Chat 신규 등록 / 기존 프로젝트 설정 | `register_chat_project`, `configure_project_chat` |
| ZIP 없는 과거 대화 텍스트 보존 / 수집 범위 | `import_chat_history`, `list_imported_chat_history` |
| MCP Chat 입력 저장·맥락 조회 / 답변 저장 | `sync_project_chat`, `save_project_reply` |
| 프로젝트 선택·중지·재개 | `register_recording_project`, `set_project_recording` |
| 저장 상태와 등록 목록 | `get_recording_status`, `list_recording_projects` |
| 원문 읽기·명시적 가져오기 | `list_records`, `read_record`, `import_project_records` |
| 대화 목록·이어 읽기·일반 Markdown 내보내기 | `list_project_conversations`, `read_project_conversation`, `export_project_conversations` |
| Claude 내보내기 미리보기·선택 가져오기 | `preview_claude_export`, `import_selected_claude_records` |
| 노트 재생성·맥락 복원 | `rebuild_record_views`, `get_recording_context` |
| 명시적 요청에 한한 기존 메모 편집 | `create_project_topic`, `record_project_decision`, `update_project_links` |
| 검색·네이티브 그래프 | `search_notes`, `read_note`, `get_note_graph`, `find_missing_links`, `find_orphan_notes` |
| 이전 작업 상태 호환 (자동 호출 안 함) | `get_work_context`, `begin_work`, `checkpoint_work`, `handoff_work`, `update_work_context`, `mark_project_context` |
| 기존 파일럿 전환 | `preview_record_migration`, `apply_record_migration` |

CLI는 같은 서비스에 UTF-8 JSON 인자를 전달합니다. 예: `python server.py record-register --input project.json`. 전체 명령은 `python server.py --help`에서 확인합니다. [사용 안내](docs/recording.md) · [AI 작업 규칙](docs/agent-workflow.md).

`read_project_conversation`의 `next_cursor`가 있으면 같은 대화 ID와 커서로 계속 읽습니다. `export_project_conversations`는 새 폴더에 `index.md`와 상대 링크를 사용하는 대화 Markdown을 만듭니다. Obsidian 플러그인 없이도 읽을 수 있습니다. 기존 MCP 서버는 코드 변경 후 재연결해야 새 도구와 지침을 사용합니다.

## 검증과 전환

```powershell
python -B -m unittest discover -s tests
python -B examples/recording_demo.py --output-dir C:/path/to/new-synthetic-recording
```

데모는 새 가상 vault만 만들며 실제 계정·과거 전사 파일을 읽지 않습니다. 기존 파일럿은 원문 해시와 수집 목록을 비교한 뒤 새 저장소로 전환하고 이전 DB를 보존합니다. 제거된 코드와 해당 API만 검사하던 테스트는 `review/retired-code`에 참고용 텍스트로 보관했습니다. 현재 런타임에는 로드되지 않습니다.

[프로젝트 기준](docs/project-direction.md) · [설계](docs/superpowers/specs/2026-10-08-record-graph-rebuild-design.md) · [구현 계획](docs/superpowers/plans/2026-10-08-record-graph-rebuild.md) · [실행 기록](docs/superpowers/plans/record-graph-progress.md)
