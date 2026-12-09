# 이전 작업 상태 관리 절차 — 자동 호출 금지

2026-11-05 이후 기본 인계에 사용하지 않습니다. 사용자가 별도로 요청할 때만 참고합니다.

# AI가 바뀌어도 작업 이어가기

Claude 일반 Chat의 현재 경로는 [MCP 대화 기록](mcp-chat.md)이다. `configure_project_chat`이 반환한 지침을 프로젝트에 한 번 적용하고, 매 입력은 `sync_project_chat`, 답변 출력 전에는 `save_project_reply`를 사용한다. 모델이 전달한 텍스트와 실제 서비스 원문을 혼동하지 않는다. 브라우저 확장·보조 탭 방식은 폐기했으며 아래 작업 상태 갱신 절차는 중요한 상태 변경 때만 추가로 적용한다.

개발 목적과 우선순위는 [원문 보존 중심의 프로젝트 기준](project-direction.md)을 따릅니다. 사용자 지시·결정과 AI 답변의 수집 원문을 보존하고, 사람이 읽는 기록과 AI 맥락을 출처가 연결된 파생 자료로 만듭니다. AI 발언만으로 실행·성과·사용자 확인을 확정하지 않습니다.

프로젝트의 현재 작업은 `projects/<프로젝트>/작업 현황.md`에서 조정합니다. 공유 작업이 초기화된 프로젝트에서는 오래된 진행 요약보다 이 작업 노트를 우선하되, 사실 확인은 연결된 원문과 실행 근거로 돌아갑니다. 검색용 SQLite 인덱스는 파생 데이터이며 records/raw와 receipts, 수동 주제·결정·메모는 보존 대상입니다. 아래 절차는 현재 상태 갱신에 계속 적용하며, 새 자동 기록·정리 기능의 완료 여부는 별도 검증합니다.

## 매번 지킬 순서

새 설계의 선행 조건은 사용자의 직접 요청에 따른 프로젝트 저장 등록이다. 모든 프로젝트를 자동 초기화하거나 수집하지 않는다. register_recording_project로 한 번 등록하고 set_project_recording으로 중지·재개한다. 설치 성공과 실제 훅 수신은 get_recording_status로 구분한다. 대화 기록 정리는 사람이 나중에 활용할 수 있도록 제공하고 업무 사례 작성이나 별도 성과 검증 기능은 만들지 않는다.

1. `get_recording_context(project_id)`로 원문 참조·수집 범위·요약 미반영 여부를 확인하고 `get_work_context(project_name)`로 최신 내용을 읽습니다. `goal`, `current_status`, `next_steps`, `blockers`, `evidence`, `content_hash`를 확인합니다.
2. 작업을 시작할 때 `begin_work(project_name, agent_id, expected_hash, lease_minutes=30)`를 호출합니다. `expected_hash`에는 방금 읽은 `content_hash`를 사용합니다. 성공 응답의 `session_id`와 새 `content_hash`를 보관합니다.
3. 의미 있는 진행이 생기거나 작업 시간이 길어지면 `checkpoint_work`로 상태와 근거를 기록하고 세션을 연장합니다. 매 쓰기에는 직전 성공 응답의 해시를 사용합니다.
4. 다른 AI로 전환하거나 작업을 멈추기 전에 `handoff_work`로 완료 내용·다음 행동·막힌 점·근거를 남기고 소유권을 해제합니다. 다음 AI는 반드시 1번부터 다시 시작합니다.

처음 사용하는 프로젝트라면 `initialized: false`를 확인한 뒤 명시적인 자료를 근거로 `initialize_shared_work(project_name, goal, current_status, next_steps, sources=None, expected_hash=None)`를 한 번 호출합니다. `sources`에는 참고한 노트나 자료를 문자열 목록으로 적습니다. 과거 기록을 옮길 때는 날짜와 당시 상태임을 표시하고 지금 검증한 결과처럼 쓰지 않습니다. 미완료 작업은 다시 초기화해 덮어쓸 수 없습니다. 완료된 작업을 새 목표로 교체할 때는 최신 `expected_hash`가 필요하며 이전 상태는 이력과 백업에 남습니다.

## 호출 인자

아래 이름은 MCP 도구 이름입니다. `next_steps`, `completed`, `blockers`, `evidence`, `sources`는 문자열 목록입니다.

```text
get_work_context(project_name)
list_shared_work()
initialize_shared_work(project_name, goal, current_status, next_steps,
                       sources=None, expected_hash=None)
begin_work(project_name, agent_id, expected_hash, lease_minutes=30)
checkpoint_work(project_name, session_id, expected_hash,
                current_status, next_steps,
                completed=None, blockers=None, evidence=None,
                lease_minutes=30)
handoff_work(project_name, session_id, expected_hash,
             current_status, next_steps,
             completed=None, blockers=None, evidence=None,
             status="ready")
```

`checkpoint_work`의 `current_status`는 지금 상태를 짧게 설명합니다. `next_steps`에는 다음 AI가 실행할 수 있는 구체적인 행동을 적습니다. `evidence`에는 실제 확인한 테스트 명령과 결과, 관련 파일이나 변경 링크를 적습니다. 성공 응답에서 반환한 전체 상태를 확인한 뒤 다음 행동을 이어갑니다.

인계 상태는 다음 중 하나입니다.

| 상태 | 사용 시점 |
| --- | --- |
| `ready` | 다음 사람이 바로 이어서 할 수 있음 |
| `blocked` | 진행을 막는 조건이 있으며 해결이 필요함 |
| `done` | 실제 완료 근거가 있고 막힌 점과 다음 행동이 모두 비어 있음 |

`done`은 `evidence`가 있어야 하고 `blockers`, `next_steps`가 빈 목록이어야 합니다. 단순한 중단이나 AI 교체에는 `ready`를 사용합니다.

## 충돌이나 세션 만료 시

다른 AI가 유효한 세션을 가지고 있다면 임의로 소유권을 덮어쓰지 않습니다. 같은 `agent_id` 문자열을 쓰는 것만으로 다른 세션의 권한을 얻을 수 없습니다. 세션이 만료되면 기존 `session_id`로 기록할 수 없으므로 최신 상태를 읽고 새로 `begin_work`를 호출합니다.

해시 충돌은 다른 AI 또는 사람이 내용을 바꿨다는 신호입니다. `get_work_context`로 다시 읽어 변경 내용을 반영한 뒤 올바른 세션과 최신 해시로 재시도합니다. 예전 전체 문서를 그대로 덮어쓰거나 일반 노트 편집 도구로 우회하지 않습니다. 정식 작업 노트는 일반 replace/append/restore/move/merge와 backlink 수정 경로에서 보호됩니다.

한 프로젝트에는 한 세션만 기록 권한을 가집니다. 서로 다른 프로젝트는 독립적입니다. 이 잠금은 같은 로컬 파일시스템의 공유 상태 갱신을 조정하며, 실제 코드 파일 편집을 강제로 막지는 않습니다. 코드 편집 충돌은 작업 범위 조정이나 작업 디렉터리 분리로 관리하세요.

클라이언트 연결은 [설정 안내](shared-work-clients.md)를 따릅니다. 서버 코드를 바꾼 뒤에는 각 클라이언트에서 재연결하고 도구 호출로 확인해야 합니다.

요약을 갱신한 뒤 실제로 읽고 반영한 기록까지 mark_project_context(project_id, through_sequence, expected_work_hash)로 표시합니다. 결정은 record_project_decision에 메시지 출처를 연결하고, 주제 관계는 create_project_topic/update_project_links를 사용합니다. 원문은 read_record로 검증합니다.
