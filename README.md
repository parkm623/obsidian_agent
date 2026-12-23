# Obsidian Records

선택한 프로젝트의 사용자 질문과 AI 답변을 대화 제목별로 보존합니다. 사람은 Obsidian에서 읽고, 다른 AI는 같은 대화 원문을 이어 읽습니다.

**2026-11-05 대화 보관소:** 자동 해석·주제·결정·현재 상태 정리는 하지 않습니다. 해석은 사용자가 별도로 요청할 때만 수행합니다. [현재 제품 기준](docs/project-direction.md) · [설계](docs/superpowers/specs/2026-11-05-conversation-vault-design.md).

## Windows 설치 방식

개인용 Google 앱을 만든 계정은 [Install-Obsidian-Agent.cmd](Install-Obsidian-Agent.cmd) 한 개로 새 PC를 설정할 수 있습니다. **Download raw file**로 내려받은 뒤 실행하고 Google 로그인과 복원 설정을 확인하세요. [새 PC 설치와 인증 정보 처리](docs/personal-cmd.md)

기존 [개인용 EXE와 JSON을 사용하는 설치 방식](docs/windows-setup.md)도 지원합니다. 다른 Google 계정으로 시작하는 [다중 사용자용 설치 방식](docs/public-setup.md)은 공개 전 테스트 단계입니다. 개인용 EXE와 로그인 정보를 공유하지 마세요.

## 사용 흐름

1. 프로젝트에서 **“이 프로젝트 옵시디언에 백업해줘”**라고 요청합니다.
2. MCP 서버가 연결 시 모든 AI에 공통 지침을 보냅니다. 등록된 작업 폴더는 자동으로 대조합니다. 폴더 없는 채팅은 처음에 사용자가 선택한 서비스와 프로젝트 ID를 한 번 연결합니다. [프로젝트 식별과 설정 방법](docs/mcp-chat.md#프로젝트-자동-식별)
3. 일별 저장을 설정하면 새 채팅에서도 별도 명령 없이 같은 프로젝트의 모든 채팅에서 관련 문답을 찾습니다. 한국 시간 기준 채팅별 하루 첫 질문에 최대 8,000자의 발췌를 전달합니다. “맥락 확인해줘”라고 하면 다시 읽습니다. [Claude Desktop에서 매 문답 저장](docs/claude-project-instructions.md)을 사용하는 프로젝트는 질문과 출력 예정 답변을 받을 때마다 노트에 반영하고, 동기화 대상이면 Drive로 전송합니다. [일별 수집](docs/daily-chat.md)은 기존 대기분과 서비스 원문을 처리합니다.
4. **“이 프로젝트 저장 중지해줘”**는 새 수집과 자동 맥락 주입을 중지합니다. 기존 기록은 남습니다.

미등록 프로젝트는 기본 비활성입니다. 기존 Codex·Claude Code 훅은 지원 이벤트를 수집하는 별도 경로입니다. MCP Chat은 도구에 실제 전달된 내용만 저장하며, 프로젝트 지침 적용과 실제 도구 호출 확인을 구분합니다.

Claude Desktop에서 프로젝트 ID가 자동으로 전달되지 않으면 [Claude 프로젝트에 한 줄 설정하기](docs/claude-project-instructions.md)를 따릅니다. 조회 범위와 저장 규칙은 MCP가 관리합니다. [대화 연결과 제목 동기화](docs/mcp-chat.md)도 지원합니다.

## 프로젝트별 설정

Obsidian에서 **프로젝트 관리** 노트를 열면 프로젝트 고정 번호, 연결된 AI와 현재 설정이 보입니다. 처음에는 AI에게 “프로젝트 관리 노트 만들어 줘”라고 요청하거나 프로젝트 폴더에서 `python -X utf8 server.py project-note`를 실행하세요.

1. 바꿀 프로젝트에서 **자동 저장**, **이전 대화 자동 참고**, **Google Drive 백업·동기화**를 각각 체크하거나 해제합니다. 파일도 주고받으려면 각 PC에서 **일반 노트·내 메모·첨부파일 동기화**를 함께 켭니다.
2. 맨 아래 **변경 사항 적용**을 체크합니다. 다음 질문, MCP 시작 또는 Drive 동기화 시 한 번 처리합니다.
3. 적용 체크가 풀리고 위 표에 원하는 값이 표시되는지 확인합니다. 대화와 메모는 지워지지 않습니다.

처음 변경하기 전에 사용 중인 모든 PC의 MCP를 새 버전으로 다시 연결하세요. [설정별 적용 범위와 미리보기·복구 방법](docs/project-management.md)을 참고하세요.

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

같은 대화는 날짜가 바뀌어도 같은 노트에 추가합니다. 제목을 받지 못하면 첫 사용자 발화로 표시하며, 그것도 없으면 ‘제목 없는 대화’로 표시합니다. 같은 제목이어도 다른 대화는 합치지 않습니다. Windows에서 [Claude 제목 자동 연결](docs/mcp-chat.md)을 켜면 질문과 시각을 대조한 뒤 `연결 대기` 노트를 실제 제목으로 `대화` 폴더에 옮기고 주소를 표시합니다. 본문의 JSON·해시는 내부 기록으로 옮기고, 코드는 코드 블록으로 읽을 수 있습니다. 빈 사용자 입력은 ‘본문을 확보하지 못했습니다’로 표시합니다.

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

기존 Google Drive 동기화를 사용하는 새 Windows PC에서는 [개인용 설치 파일로 한 번에 복원하기](docs/windows-setup.md)를 권장합니다. 설치 파일을 실행하고 같은 Google 계정으로 로그인한 뒤, 개발 폴더·노트·AI 연결을 한 화면에서 확인합니다. 기존 파일이 있는 보관함은 보호합니다.

여러 PC에서 같은 대화와 프로젝트 설정을 이어 쓰려면 [Google Drive 양방향 동기화](docs/drive-sync.md)를 설정합니다. MCP 연결, 첫 질문과 저장 시점에만 확인하며 별도 상주 프로그램을 설치하지 않습니다. 동기화는 기본적으로 꺼져 있으며 기존 예약 백업과 별도 폴더를 사용합니다.

Obsidian에서 직접 쓴 [일반 노트·내 메모·첨부파일](docs/note-sync.md)도 같은 Drive로 동기화할 수 있습니다. 각 PC의 **프로젝트 관리.md**에서 원하는 프로젝트만 켜세요. Obsidian Sync 구독은 필요 없고, 기존 파일과 변경 이력은 Google Drive 저장 공간을 사용합니다.

새 PC에서 백업을 가져올 때는 [Google Drive 최초 복원](docs/new-pc-restore.md)을 먼저 진행합니다. 한 번 승인하면 빈 보관소에 프로젝트별 대화와 설정, 그룹, 고정 번호를 함께 복원합니다. 기존 보관소가 있으면 자동 복원은 Drive에 접속하지 않습니다.

Python 3.11 이상과 기존 `requirements.txt` 의존성이 필요합니다. `obsidian_agent.toml`의 `vault_path`를 이미 존재하는 vault에 맞춥니다. 각 클라이언트의 `OBSIDIAN_AGENT_CONFIG`는 같은 설정 파일을 사용합니다.

```powershell
pip install -r requirements.txt
python server.py
```

MCP로 연결한 뒤 `get_system_status`에서 실제 vault를 확인합니다. Code 프로젝트 등록에는 `project_root`, `project_name`, `clients`를 전달합니다. 폴더 없는 채팅은 `project_name`과 실제 `service`를 전달합니다. 이전 호출과의 호환성을 위해 `service`를 생략하면 `claude`가 적용됩니다. Chat 전용 등록에는 Code 훅을 설치하지 않습니다. 과거 대화 export 가져오기는 앞으로의 저장과 별개입니다.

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

CLI는 같은 서비스에 UTF-8 JSON 인자를 전달합니다. 예: `python server.py record-register --input project.json`. 전체 명령은 `python server.py --help`에서 확인합니다. [사용 안내](docs/recording.md) · [AI 작업 규칙](docs/agent-workflow.md).

### 자동 저장 상태와 누락 확인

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

마지막 수신 이후 시간이 지났거나 마지막 발화가 질문이라는 이유로 누락을 판정하지 않습니다. `missing_details`에 본문을 받지 못한 이벤트의 역할·사유·기록 ID가 있습니다. 실제 유실 여부는 원본과 대조해야 합니다. [대조 방법과 재처리 기준](docs/daily-chat.md#저장-상태와-원문-대조)을 참고하세요.

### 대화 탐색

| 작업 | MCP | CLI |
|---|---|---|
| 연결된 대화를 묶어서 찾기 | `list_project_conversations(project_id, view="compact")` | `conversation-list` |
| 이어쓰기 전의 채팅을 각각 확인하기 | `list_source_conversations(project_id)` | `conversation-sources` |
| 원문을 나눠 읽기 | `read_project_conversation(project_id, conversation_id, view="compact")` | `conversation-read` |

`compact` 목록에는 대화 ID, 제목, 서비스, 메시지 수, 최근 수집 시각, 원문 대조 전 문답 수, 누락 본문 수가 있습니다. 상세 조회에서는 대화 정보만 줄이고 메시지와 `next_cursor`를 유지합니다. 다음 페이지는 같은 대화 ID와 반환된 커서를 사용합니다. 노트 경로와 수신 기록 ID를 확인하려면 `view="full"`을 사용합니다. 목록과 상세 조회 모두 옵션을 생략하면 기존 전체 형식을 반환합니다.

원본 채팅 목록은 명시적으로 이어 붙인 채팅도 프로젝트 안에서 각각의 `source_conversation_id`로 표시합니다. 이 ID는 채팅 식별용입니다. 기존 `read_project_conversation`은 연결된 채팅 중 어느 ID를 넘겨도 연결된 대화 전체를 읽습니다. 세 조회 도구는 저장된 원문을 검증하며 노트를 다시 생성하지 않습니다.

`export_project_conversations`는 새 폴더에 `index.md`와 상대 링크를 사용하는 대화 Markdown을 만듭니다. Obsidian 플러그인 없이도 읽을 수 있습니다. 기존 MCP 서버는 코드 변경 후 재연결해야 새 도구와 지침을 사용합니다.

### 프로젝트 그룹과 개별 채팅 선택

Claude와 Codex의 프로젝트 구성이 달라도 등록된 프로젝트에서 필요한 대화만 한 그룹으로 묶어 읽을 수 있습니다. 예를 들어 “Codex 개발 프로젝트 전체와 Claude 업무 프로젝트의 정산 채팅만 ‘정산 개발’ 그룹으로 묶어 줘”라고 지정합니다. 같은 프로젝트나 채팅을 여러 그룹에 넣을 수 있습니다.

**고정 번호**는 프로젝트 번호와 그 안의 채팅 번호를 함께 씁니다. `1-8`은 1번 프로젝트의 8번 원본 채팅입니다. 다른 프로젝트의 8번과 구분하려면 두 번호를 함께 알려 주세요. 같은 Vault를 연결한 Claude와 Codex에서 이 번호를 공유합니다.

첫 조회 또는 관리 노트 갱신 때 프로젝트는 등록 순서대로, 채팅은 프로젝트별로 번호를 배정합니다. 새 항목은 다음 빈 번호를 받습니다. 제목, 마지막 수신일, 표시 순서가 달라져도 기존 번호는 유지하며 사라진 번호를 재사용하지 않습니다. `.obsidian_agent/display-numbers.json`에는 ID와 번호 대응표 및 검증값만 기록합니다. 새 PC에서는 프로젝트와 원문을 복원한 뒤 **첫 목록 조회 전에** [그룹 설정과 고정 번호를 함께 복원](#그룹-설정-백업과-복원)하세요.

1. `list_recording_projects`로 등록된 프로젝트를 확인합니다. 개별 채팅은 `list_source_conversations(project_id)`에서 제목과 서비스를 확인하고 해당 프로젝트의 `source_conversation_id`를 선택합니다.
2. `create_project_group`에 아래 형식으로 인자를 전달합니다. CLI에서는 실제 ID로 바꾼 JSON을 UTF-8로 저장하고 `python server.py group-create --input group.json`을 실행합니다.
3. 반환된 `group_id`로 `list_group_conversations(group_id=...)`를 호출합니다. 목록의 `project_id`와 `source_conversation_id`를 같은 그룹 ID와 함께 `read_group_conversation`에 전달합니다. 같은 노트에 연결된 다른 채팅은 따라가지 않습니다.

```json
{
  "name": "정산 개발",
  "members": [
    {"project_id": "<Codex 프로젝트 ID>", "mode": "all"},
    {
      "project_id": "<Claude 프로젝트 ID>",
      "mode": "selected",
      "source_conversation_ids": ["<정산 채팅 ID>"]
    }
  ]
}
```

| 작업 | MCP | CLI |
|---|---|---|
| 그룹 만들기·목록·상세 | `create_project_group`, `list_project_groups`, `get_project_group` | `group-create`, `group-list`, `group-get` |
| 이름 변경·구성 전체 교체·삭제 | `update_project_group`, `delete_project_group` | `group-update`, `group-delete` |
| 프로젝트 또는 개별 채팅 추가·해제 | `add_group_member`, `remove_group_member` | `group-add`, `group-remove` |
| 프로젝트별 기본 그룹 지정·해제 | `set_default_search_group` | `group-default` |
| 선택 범위의 목록·원문 조회 | `list_group_conversations`, `read_group_conversation` | `group-conversations`, `group-read` |
| 메시지 검색·앞뒤 문맥 조회 | `search_group_messages`, `read_group_message_context` | `group-search`, `group-context` |

- `all`은 앞으로 저장되는 새 채팅도 포함합니다. `selected`는 지정한 채팅의 새 발화만 추가로 표시합니다. 한 그룹에서 같은 프로젝트는 한 가지 방식으로만 지정합니다.
- 편집·삭제·멤버 변경 시 `get_project_group`의 최신 `revision`을 `expected_revision`에 넣습니다. `remove_group_member`에서 `source_conversation_ids`를 생략하면 프로젝트 전체를 그룹에서 뺍니다. 모드를 바꾸려면 `update_project_group`에 유지할 다른 프로젝트까지 포함한 전체 `members`를 전달합니다.
- `set_default_search_group(project_id, group_id)`로 해당 프로젝트가 속한 그룹 하나를 지정하면 `list_group_conversations(project_id=...)`로 기본 그룹을 조회할 수 있습니다. 기본 그룹 해제는 `group_id`에 `null`을 전달합니다. 기본값이 없으면 조회가 중단됩니다.
- 중지된 프로젝트는 건너뜁니다. 뒤늦은 URL 연결 등으로 선택한 채팅의 원본 세션 구성이 달라지면 `warnings`에 `source_reselection_required`가 표시됩니다. 새 범위로 읽으려면 원본 목록을 다시 확인하고 기존 선택을 해제한 뒤 채팅을 추가합니다. 프로젝트의 마지막 채팅을 빼면 해당 그룹의 기본값도 해제됩니다.
- 페이지를 넘기는 중에 그룹 구성이나 채팅 수신 기록이 바뀌면 목록을 새로 확인한 뒤 첫 페이지부터 읽습니다.

**새 채팅의 자동 참고**는 등록된 현재 프로젝트의 모든 채팅을 대상으로 합니다. 기본 그룹에 현재 프로젝트의 채팅 세 개만 골라 두어도 이후에 생긴 채팅까지 자동으로 검색합니다. 그룹 조회 도구로 그 그룹을 직접 검색하면 선택한 세 개만 조회합니다.

다른 프로젝트를 자동으로 참고하려면 현재 프로젝트와 함께 그룹에 넣고 그 그룹을 현재 프로젝트의 기본 검색 그룹으로 지정합니다. 외부 프로젝트는 `selected`로 고른 채팅 또는 `all`로 지정한 전체 채팅만 허용합니다. 기본 그룹을 해제하면 이후 자동 조회는 현재 프로젝트 안에서만 이루어집니다.

그룹 설정은 대화 수집과 Drive 백업 대상을 변경하지 않습니다. 그룹을 삭제해도 원문과 노트는 남습니다. 그룹 정보는 Vault의 `.obsidian_agent/project-groups.json`에 본문 없이 별도로 저장합니다. 개별 프로젝트 백업 ZIP에는 해당 프로젝트 전체가 들어가며 그룹 설정은 포함되지 않습니다.

### Obsidian에서 그룹 관리하기

MCP 서버를 재연결한 뒤 **“옵시디언 그룹 관리 노트에 1번과 3번 프로젝트의 전체 채팅 체크박스를 보여 줘”**라고 요청합니다. Obsidian에서 `프로젝트 그룹/그룹 관리.md`를 엽니다. 별도 플러그인은 필요 없습니다.

1. **새 그룹**은 `- 새 그룹 이름` 뒤에 한 칸 띄우고 이름을 적습니다. **기존 그룹**에 추가할 때는 새 이름을 비워 두고 ‘채팅 선택’에서 `추가할 그룹` 하나를 체크합니다.
2. 프로젝트별 목록에서 원하는 채팅을 체크합니다. 여러 프로젝트에서 한 번에 고를 수 있습니다. **이 프로젝트의 현재 목록 모두 선택**은 노트에 표시된 채팅만 추가합니다. 앞으로 들어올 새 채팅까지 포함하려면 프로젝트 전체 모드인 `all`을 요청합니다.
3. **“그룹 노트 변경 사항을 미리 보여 줘”**라고 요청합니다. 적용할 내용을 확인하고 **“미리 본 변경 사항을 적용해 줘”**라고 요청하면 설정과 관리 노트가 갱신됩니다. 노트를 저장하는 것만으로 설정이 바뀌지는 않습니다.

그룹 제목은 `##` 뒤에서 고칩니다. 그룹에 있는 프로젝트나 채팅을 빼려면 상단 구성의 체크를 해제하세요. 마지막 채팅을 빼면 해당 프로젝트도 그룹에서 빠집니다. 기본 그룹을 바꿀 때는 이전 체크를 해제하고 새 그룹에 체크합니다. 그룹 삭제는 해당 그룹의 `그룹 삭제`만 체크합니다. 같은 그룹에서 제거와 추가는 따로 적용합니다.

체크박스 목록은 노트를 갱신한 시점의 원본 채팅입니다. 제목을 수집하지 못한 경우 첫 메시지를 노출하지 않고 ‘제목 미수집’과 번호를 표시합니다. 새 채팅이 필요하면 작성 중인 변경을 먼저 적용하거나 되돌린 다음 갱신을 요청하세요. 이름이나 번호 뒤의 숨은 표시는 편집하지 마세요. 목록을 숨겨도 이전 관리 노트 사본에는 채팅 제목이 남을 수 있습니다.

MCP `refresh_group_note(picker_project_ids=[...])` 또는 CLI `group-note --input`에 활성 프로젝트의 실제 ID 목록을 전달하면 체크박스 범위를 지정할 수 있습니다. 인자를 생략하면 기존 표시 대상을 유지하며, 빈 배열을 보내면 목록을 숨깁니다. 처음 생성할 때는 표시 대상을 지정해야 목록이 나타납니다.

이전 MCP 연결에 번호나 체크박스 옵션이 보이지 않으면 해당 서버를 다시 연결하세요. 로컬에서는 다음 PowerShell 예시처럼 1번 프로젝트만 표시할 수도 있습니다. 첫 줄에서 프로젝트가 하나로 확인된 경우에만 관리 노트를 갱신합니다.

```powershell
$selected = @((python -X utf8 server.py record-projects | ConvertFrom-Json) | Where-Object { $_.project_number -eq 1 -and $_.enabled })
if ($selected.Count -eq 1) {
    @{picker_project_ids = @($selected[0].project_id)} | ConvertTo-Json -Compress | python -X utf8 server.py group-note --input -
}
```

프로젝트나 채팅 추가는 “정산 개발 그룹에 Claude 업무의 정산 채팅만 추가해 줘”처럼 요청할 수 있습니다. 직접 추가하려면 기존 그룹 아래 `- 추가할 항목` 한 줄을 다음 형식으로 편집합니다. 실제 ID는 `list_recording_projects`와 `list_source_conversations`에서 확인합니다. 노트에 짧게 표시된 채팅 ID 대신 전체 ID를 사용합니다.

```text
- 추가할 항목 <프로젝트 ID> 전체
- 추가할 항목 <프로젝트 ID> <원본 채팅 ID> <원본 채팅 ID>
```

ID를 직접 입력하는 방식은 한 번에 그룹당 한 프로젝트를 추가할 수 있습니다. 두 예시 중 필요한 형식 하나만 사용합니다. 전체와 개별 선택 사이의 전환은 `update_project_group`에서 전체 구성을 확인하고 진행합니다.

- 전체 프로젝트에는 프로젝트 노트 링크가 표시됩니다. 개별 채팅은 생성 당시의 단독 원본 노트와 현재 파일이 일치할 때만 링크를 만듭니다. 다른 채팅이 함께 있는 노트나 첫 발화를 제목으로 쓰는 채팅은 직접 링크를 생략합니다. 링크는 정적이므로 대화를 이어 붙이거나 이동한 뒤에는 노트를 갱신합니다. 최신 선택 범위는 그룹 조회 도구에서 확인합니다.
- **내 메모** 아래에는 자유롭게 기록할 수 있습니다. 새로고침은 메모를 보존하며 관리 노트를 교체할 때 이전 파일을 `.obsidian_agent/group-note-backups/`에 남깁니다. 관리 영역의 다른 문구나 항목 순서를 바꾸면 덮어쓰기를 중단합니다. 복구하려면 편집본을 다른 이름으로 보존한 뒤 관리 노트를 다시 생성합니다.
- 다른 도구로 그룹을 수정하거나 복원했을 때는 “그룹 관리 노트를 새로고침해 줘”라고 요청합니다. 이전 설정에 기반한 편집본은 바로 적용할 수 없습니다.

### 그룹 설정 백업과 복원

“그룹 설정과 고정 번호를 한 파일로 백업해 줘”라고 요청합니다. 수동 내보내기는 번호표가 있을 때 **그룹 설정과 고정 번호를 하나의 JSON 파일**로 저장합니다. 기존 프로젝트별 대화 ZIP은 별도로 보존하세요. 통합 백업으로 프로젝트를 새로 등록하거나 대화 본문을 복원할 수는 없습니다.

| 백업에 담기는 정보 | 범위 |
|---|---|
| 그룹 설정 | 그룹 이름과 ID, 프로젝트별 기본 그룹, 전체·개별 채팅 선택과 원본 식별 정보 |
| 고정 번호 | Vault에서 발급한 모든 프로젝트·채팅 ID와 번호의 대응표. 그룹에 없는 채팅과 사라진 항목의 예약 번호도 포함 |
| 제외 항목 | 채팅 제목·본문, 첨부, 개인 메모, 관리 노트, 프로젝트 등록 및 Drive 정책 |

백업만으로 새 번호를 발급하지 않습니다. 번호표가 없거나 `include_numbers=false`이면 그룹 전용 v1 파일을 만듭니다. 번호표만 존재할 때는 v2 파일에 번호만 담아 기존 그룹을 유지합니다. 통합 백업 도중 손상된 번호표를 발견하면 저장을 중단합니다.

Drive 예약은 승인된 범위를 따릅니다. 기존 명령은 그룹 설정만 처리합니다. 번호까지 포함하도록 지정한 예약은 `--include-numbers`를 사용하며 번호만 바뀌어도 새 검증이 필요합니다. [자동 백업 절차와 상태 확인](docs/google-drive-backup.md#그룹-설정-자동-백업)을 참고하세요.

| 작업 | MCP | CLI |
|---|---|---|
| 관리 노트 만들기·갱신 | `refresh_group_note` | `group-note` |
| 노트 변경 확인·적용 | `preview_group_note_changes`, `apply_group_note_changes` | `group-note-preview`, `group-note-apply` |
| 그룹 설정과 고정 번호 내보내기 | `export_group_settings` | `group-export` |
| 전체 복원 미리보기·적용 | `preview_group_restore`, `restore_group_settings` | `group-restore-preview`, `group-restore` |

예를 들어 “그룹 설정을 `D:/Backups/groups-20261217.json`에 백업해 줘”라고 요청합니다. 복원할 때는 먼저 “이 파일로 복원하면 어떤 그룹과 기본값이 바뀌는지 보여 줘”라고 요청합니다.

1. 새 Vault에서는 그룹이 참조하는 프로젝트와 원문을 먼저 복원합니다. 해당 프로젝트 ID가 없거나 선택한 채팅이 사라지거나 합쳐졌으면 복원을 중단합니다. 번호표에만 남은 ID는 예약 상태로 보존됩니다. 중지된 프로젝트는 계속 중지 상태입니다.
2. **그룹 설정은 전체 교체하고 고정 번호는 병합합니다.** 미리보기의 `groups_included`와 `numbers_included`로 적용 범위를 확인합니다. `number_changes`는 추가할 번호와 백업 이후 새로 발급되어 유지되는 번호 수를 보여 줍니다. 같은 ID에 다른 번호가 있거나 한 번호를 서로 다른 ID가 쓰면 `number_conflict`로 두 파일 모두 복원을 중단합니다. 구버전 v1 파일은 기존 번호를 건드리지 않습니다.
3. 미리보기에서 삭제될 그룹, 기본값, 경고와 차단 사유를 확인한 뒤 승인한 경우에만 적용합니다. 입력 파일이나 현재 설정이 바뀌면 다시 미리 봅니다. 그룹이 교체되면 이전 검색 결과와 페이지 커서가 만료됩니다. 그룹 관리 노트는 따로 갱신합니다.
4. 교체 전 정상 설정은 `.obsidian_agent/group-settings-backups/`에 보관합니다. `rollback_path`가 있으면 그 파일로 같은 미리보기·복원 절차를 진행할 수 있습니다. 이전 그룹으로 되돌려도 이미 발급된 번호는 재사용하지 않습니다.

현재 파일이 손상되면 미리보기에 `current_settings_invalid` 또는 `current_numbers_invalid` 경고가 표시됩니다. 해당 파일에 대해서는 기존 값과의 비교가 불가능합니다. 정상 백업으로 교체하면 기존 손상 파일을 `damaged_path` 또는 `damaged_numbers_path`에 바이트 그대로 남깁니다. 이 파일은 손상 상태를 보존하는 용도이며 복원 입력으로 사용할 수 없습니다. 백업 자체의 형식이나 체크섬이 잘못된 경우에는 복원하지 않습니다.

CLI에서는 `python server.py <명령> --input <인자 파일>`로 UTF-8 JSON을 전달합니다. `group-note`와 `group-note-preview`에는 인자가 필요 없습니다. 아래는 명령별 입력입니다. 인자 파일과 내보낼 백업 파일은 서로 다른 파일입니다.

| 명령 | JSON 인자 |
|---|---|
| `group-note-apply` | `{"preview_token":"<노트 변경 미리보기 토큰>"}` |
| `group-export` | `{"destination":"D:/Backups/groups-20261217.json"}` |
| `group-export` (그룹 전용) | `{"destination":"D:/Backups/groups-only.json","include_numbers":false}` |
| `group-restore-preview` | `{"source":"D:/Backups/groups-20261217.json"}` |
| `group-restore` | `{"source":"D:/Backups/groups-20261217.json","preview_token":"<복원 미리보기 토큰>"}` |

### 그룹에서 메시지와 앞뒤 문맥 찾기

“정산 개발 그룹에서 `DEMOAPI-129`를 찾아서 앞뒤 두 발화씩 원문으로 보여 줘”처럼 요청합니다. 오래된 대화도 수집된 범위에서 찾습니다. 제목이나 개인 메모는 검색하지 않습니다.

1. `search_group_messages(query="DEMOAPI-129", group_id=...)`를 호출합니다. 프로젝트의 기본 그룹을 사용할 때는 `group_id` 대신 `project_id`만 지정합니다. 이때 기본 그룹에 속한 다른 프로젝트의 선택된 채팅도 검색합니다.
2. 응답의 `group_id`와 원하는 `results` 항목의 `project_id`, `source_conversation_id`, `hit_id`를 `read_group_message_context`에 전달합니다. 같은 노트에 연결된 다른 채팅은 문맥에 섞이지 않습니다.
3. 결과가 더 있으면 같은 그룹과 검색어로 `next_cursor`를 `cursor`에 넣어 이어서 검색합니다. 그룹 구성이나 원문이 바뀌어 이전 결과가 만료되면 같은 범위에서 다시 검색합니다.

CLI에서 `python server.py group-search --input search.json`과 `python server.py group-context --input context.json`을 차례로 실행할 때의 입력 예시입니다. 꺾쇠 부분을 실제 ID로 바꿉니다.

`search.json`

```json
{"group_id": "<그룹 ID>", "query": "DEMOAPI-129", "limit": 5}
```

`context.json`

```json
{
  "group_id": "<검색 응답의 group_id>",
  "project_id": "<결과 항목의 project_id>",
  "source_conversation_id": "<결과 항목의 source_conversation_id>",
  "hit_id": "<결과 항목의 hit_id>",
  "before": 2, "after": 2, "max_chars": 4000
}
```

- **검색**은 1~200자의 문자열을 대소문자 구분 없이 포함하는 발화를 찾습니다. 공백과 기호는 그대로 비교하며 공백만 입력할 수 없습니다. 같은 메시지에 여러 번 나오면 첫 위치를 중심으로 최대 400자를 한 건으로 돌려줍니다. 최근 수신순으로 기본 5건, 최대 20건입니다.
- **문맥**은 같은 원본 채팅에서 앞뒤 각각 0~10개 발화를 읽습니다. 기본은 앞뒤 2개씩이며 본문 합계는 기본 4,000자, 설정 범위는 512~12,000자입니다. 긴 발화는 일치 지점과 인접한 문맥을 우선해서 자릅니다. `messages[match_index]`가 일치한 발화입니다. `complete`는 해당 발화의 전체 본문이 표시됐는지를 나타냅니다.
- **출처**에는 서비스, 발화자, 수신 시각, 확보한 원본 시각, 수신 기록 ID와 메시지 ID가 포함됩니다. `match_start`와 `match_end`는 해당 메시지의 원문에서 0부터 센 문자 위치이며 끝 위치는 포함하지 않습니다. `snippet_start`와 `text_offset`도 원문 기준입니다.
- **검증 상태**가 `pending`이면 서비스 원문과의 대조가 남은 발췌입니다. `captured`는 수신 기록에 있는 발화라는 뜻입니다. 두 상태 모두 서비스 대화 전체의 수집이나 AI 발언의 사실 여부를 보장하지 않습니다.

검색과 문맥 조회 때마다 현재 선택을 다시 확인합니다. 기존 그룹 조회와 마찬가지로 대상 프로젝트의 수신 기록과 원문 전체를 검증한 뒤 선택한 채팅만 검색합니다. 따라서 같은 프로젝트에서 선택하지 않은 원문이 손상돼도 검증이 중단되고, 프로젝트가 클수록 시간이 더 걸릴 수 있습니다.

SQLite FTS5 색인은 한 번에 그룹 한 개에 한해 메모리에서 사용합니다. 짧은 검색어, 큰 자료 또는 FTS5를 쓸 수 없는 환경에서는 같은 범위의 본문을 직접 대조합니다. 기존 SQLite 파일과 백업 ZIP에는 검색 색인을 추가하지 않습니다.

## 검증과 전환

```powershell
python -B -m unittest discover -s tests
python -B examples/recording_demo.py --output-dir C:/path/to/new-synthetic-recording
```

데모는 새 가상 vault만 만들며 실제 계정·과거 전사 파일을 읽지 않습니다. 기존 파일럿은 원문 해시와 수집 목록을 비교한 뒤 새 저장소로 전환하고 이전 DB를 보존합니다. 제거된 코드와 해당 API만 검사하던 테스트는 `review/retired-code`에 참고용 텍스트로 보관했습니다. 현재 런타임에는 로드되지 않습니다.

[프로젝트 기준](docs/project-direction.md) · [설계](docs/superpowers/specs/2026-10-08-record-graph-rebuild-design.md) · [구현 계획](docs/superpowers/plans/2026-10-08-record-graph-rebuild.md) · [실행 기록](docs/superpowers/plans/record-graph-progress.md)
