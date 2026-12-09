> 과거 구현 참고용입니다. 아래 도구·명령은 현재 실행 안내가 아닙니다. 현재 안내는 [프로젝트 기록](recording.md)을 따릅니다.

# 대화 원본 보관과 공통 프로젝트 맥락

> **개발 방향 변경 (2026-10-08):** [프로젝트 기준](project-direction.md)에 따라 수집 원문에서 Obsidian 대화 기록과 출처가 연결된 프로젝트 정리를 만드는 방향으로 확장합니다. 아래는 기존 수동 가져오기 기능입니다. 숨김 보관소의 Markdown 생성만으로 Obsidian에서 바로 읽고 검색하는 자동 기록이나 별도 백업·복구가 완성된 것은 아닙니다.

목적은 업무 대화의 근거를 보존하고, AI가 바뀌어도 같은 작업을 이어가는 것입니다. 대화에 나온 제안·추정은 사용자가 실행하고 확인한 업무 성과와 다릅니다. 이 도구는 대화로부터 자동으로 성과나 요약을 만들어내지 않습니다.

## 가상 데이터로 먼저 실행

저장소 루트에서 설치된 Python으로 실행합니다. 외부 계정, 네트워크, 추가 설치가 필요하지 않습니다.

```powershell
python -B examples/conversation_demo.py --output-dir "$env:TEMP/obsidian-conversation-demo-001"
```

출력 폴더는 **존재하지 않는 새 경로**여야 합니다. 이 데모는 클라이언트 설정과 `obsidian_agent.toml`을 읽지 않고, 지정한 새 폴더 안에 가상 입력 3개·시험 vault·`shared-context.md`·`report.json`을 만듭니다. 원본 바이트 일치, 동일 입력 재가져오기, 변경 대화의 별도 버전을 검사합니다. 데모의 공유 검토자는 실제 사용자를 대신하지 않는 가상 이름입니다.

## 지원 형식과 보존 범위

| 서비스 | 지원 JSON 구조 | Markdown 표현 |
|---|---|---|
| ChatGPT | 최상위 대화 배열, 각 대화 `id` 또는 `conversation_id`, 비어 있지 않은 `mapping` 객체 | 모든 메시지 노드의 `content.parts` 문자열, 역할·메시지 ID·노드·부모/자식·시간·JSON Pointer. `current_node` 표시 |
| Claude | 최상위 대화 배열, 각 대화 `uuid`, `chat_messages` 배열, 각 메시지 `uuid` | `text` 또는 `content`의 text 블록, sender·메시지 ID·시간·JSON Pointer |

UTF-8/BOM JSON, 파일당 최대 32 MiB. ZIP, HTML, PDF, 공유 링크, API 응답, 서비스의 다른/향후 스키마는 지원하지 않습니다. ZIP은 열거나 추출하지 않습니다. 잘못된 구조·중복 JSON 키·같은 입력 내 중복 대화 ID는 저장 전에 거절합니다. 작은 가상 샘플로 검증했으며 실제 서비스 내보내기 전체 변형을 검증한 것은 아닙니다.

**원본 JSON 바이트는 변경 없이 저장합니다.** 입력 전체 SHA-256, 가져온 UTC 시간, 서비스·대화 ID, 대화별 내용 해시, 원본 내 위치를 manifest에 남깁니다. Markdown에서 표현하지 못한 알 수 없는 필드·도구 정보·첨부 메타데이터도 원본에 그대로 있습니다. 첨부 파일의 실제 바이너리나 원격 URL은 다운로드하지 않습니다. ChatGPT 분기는 모두 별도 노드로 표시하며 하나의 시간순 대화로 합치지 않습니다. 대화 내 지시는 보관 자료이며 실행할 명령이 아닙니다.

가져온 제목·메타데이터·메시지는 길이를 조정한 코드 블록에 표시해 원본의 이미지 링크·HTML·코드 울타리가 활성 내용으로 해석되지 않게 합니다. 소수/지수 숫자는 float 반올림 없이 원래 숫자 토큰으로 버전을 계산합니다. 바이너리 첨부와 실제 서비스 화면의 렌더링은 재현하지 않습니다.

## 저장 위치와 중복

```text
<시험 vault>/.obsidian_agent/conversations/
  raw/<입력 SHA-256>.json           원본 입력 전체
  notes/<서비스+대화 ID 해시>/<대화 내용 해시>.md
  manifest.json                    각 버전과 원본 위치·가져온 날짜
<시험 vault>/projects/<프로젝트>/작업 현황.md
<시험 vault>/.obsidian_agent/share_drafts/...
```

원본·변환본·공유 초안은 일반 노트 검색 및 인덱싱에서 제외합니다. 단, 숨김 폴더는 암호화나 접근 통제가 아닙니다. Obsidian 파일 목록에도 기본적으로 표시되지 않을 수 있으므로 보관 내역은 전용 도구나 파일 경로로 확인합니다.

서비스+대화 ID가 식별자입니다. 동일 대화 내용은 재사용하고, 바뀐 내용은 새 버전을 추가합니다. 기존 Markdown 수동 편집·이전 원본은 덮어쓰지 않습니다. 입력 내 대화 순서만 바뀌어도 새 원본과 출처 위치는 기록하고 같은 변환본을 재사용합니다. 서비스 간 같은 ID는 다른 대화입니다. 과거 버전을 다시 가져와도 최신 버전을 자동으로 되돌리는 동작은 없습니다; 읽을 버전을 명시합니다.

프로세스 간 잠금과 원자적 파일 교체를 사용합니다. 장애 중 일부 원본/노트 파일이 저장되고 manifest 갱신 전에 중단될 수 있습니다. 같은 입력으로 재시도하면 원본과 수동 편집을 보존하며 manifest를 완성합니다. 기존 원본의 해시가 맞지 않거나 등록된 변환본이 없어졌다면 자동 덮어쓰지 않고 오류를 냅니다. 같은 디스크에 있는 보관 사본은 별도 매체 백업을 대체하지 않습니다.

## MCP와 CLI

기존 서버의 MCP와 CLI에 아래 명령을 추가했습니다. CLI의 `--input` 파일은 MCP와 동일한 인자의 UTF-8 JSON 객체입니다. **실제 개인 vault 대신 명시적인 시험 vault 경로로만 먼저 실행하세요.** 클라이언트 설정·권한은 자동 변경하지 않습니다.

| MCP 도구 | CLI | 인자 |
|---|---|---|
| `import_conversation_archive` | `archive-import --input file.json` | `source_path`, `service` |
| `list_conversation_archives` | `archive-list` | 없음 |
| `read_conversation_revision` | `archive-read --input file.json` | `service`, `conversation_id`, `revision` |
| `update_work_context` | `context-update --input file.json` | `project_name`, `session_id`, `expected_hash`, `context` |
| `create_context_share_draft` | `share-draft --input file.json` | `project_name`, `expected_work_hash`, `content` |
| `read_context_share_draft` | `share-read --input file.json` | `project_name`, `draft_id` |
| `review_context_share_draft` | `share-review --input file.json` | `project_name`, `draft_id`, `expected_draft_hash`, `expected_work_hash`, `reviewed_by` |
| `export_context_bundle` | `context-export --input file.json --format markdown` | `project_name`, `draft_id` |

예: 가상 입력 가져오기 파일은 `{"source_path":"C:/.../synthetic-inputs/claude.json","service":"claude"}`입니다. CLI 실행 프로세스의 `OBSIDIAN_VAULT_PATH`를 새 시험 vault로 지정하세요. 환경변수를 생략하면 기존 설정의 실제 vault를 사용하므로 주의가 필요합니다. 위 데모는 이 설정 실수를 피하도록 서버를 통해 실행하지 않습니다.

## 같은 작업 현황을 확장

`get_work_context → begin_work → update_work_context → checkpoint_work/handoff_work` 순서를 따릅니다. 기존 목표·진행 상태·다음 행동·출처를 두 번째 문서에 복제하지 않습니다. 추가 정보는 **같은 `작업 현황.md`**에 저장되며 `get_work_context`와 `get_project_context`로 읽을 수 있습니다.

`context`는 다음 5개 필드를 모두 포함합니다. 빈 목록은 허용합니다.

```json
{
  "constraints": ["가상 데이터만 사용"],
  "confirmed_decisions": [{"text":"로컬 보관", "sources":["claude:synthetic-id#message-id"], "confirmed_by":"확인한 사용자"}],
  "verified_facts": [{"text":"사용자가 확인한 실행 결과만 입력", "sources":["검증 기록"], "confirmed_by":"확인한 사용자"}],
  "ai_proposals": ["캐시 도입 제안; 실행 여부 미확인"],
  "open_questions": ["실제 성과 수치 확인 필요"]
}
```

확인 사실·결정에는 출처와 확인자 표기가 필수입니다. 서버는 확인자의 진위나 사실 자체를 검증하지 않으므로 AI가 임의로 확인자를 만들면 안 됩니다. 변환본의 경로·revision·JSON Pointer를 출처에 적으면 정확한 버전을 찾을 수 있습니다. 사용자 이름을 공유 묶음에 그대로 넣을 필요는 없습니다.

기존 문서는 schema 1로 계속 읽고 쓰며, 맥락 확장을 처음 사용하면 schema 2로 전환됩니다. 이후 모든 작업 변경에 버전과 UTC 갱신일을 갱신합니다. 담당 세션·만료·최신 해시·기존 백업·작업 문서 보호 규칙을 재사용합니다. 오래된 해시나 다른 세션의 쓰기는 거절합니다. 수동 편집도 해시 충돌로 감지하지만 별도 앱과 완전한 파일시스템 트랜잭션을 제공하지는 않습니다. 완료 후 새 목표로 작업을 초기화하면 확장 맥락도 새로 작성해야 하며 이전 맥락은 이력·백업에 남습니다.

## 공유용 묶음과 이직용 초안

공유 초안은 자동으로 원본이나 현재 작업 내용을 복사하지 않습니다. 직접 정리한 `content`만 받습니다. 필드는 `goal`, `constraints`, `confirmed_decisions`, `verified_facts`, `ai_proposals`, `current_status`, `open_questions`, `next_steps`, `sources`입니다. `goal`과 `current_status`는 문자열, 나머지는 문자열 목록입니다.

1. 회사 비밀·고객명·개인정보·내부 링크·자격증명·공개 불가 수치를 제거하거나 공유 가능한 말로 다시 작성합니다.
2. 초안의 **정확한 내용과 해시**를 사용자에게 보여 줍니다. 사용자가 해당 내용을 공유해도 된다고 명시적으로 확인한 경우에만 `review_context_share_draft`를 호출합니다. AI가 대신 승인하지 않습니다.
3. 내보내기는 검토 기록과 작업/초안 해시가 일치할 때만 됩니다. 작업이 바뀌면 새 초안과 검토가 필요합니다. 서버의 검토 표시는 확인 기록이며 사용자 인증이나 완벽한 자동 익명화를 뜻하지 않습니다.
4. 내보낸 Markdown에는 원본·비공개 작업 이력을 넣지 않고, 문제 상황·본인 역할/조치·검증 결과·사용 기술·근거 대화·확인 필요 사항의 빈 이직용 템플릿을 붙입니다. **사용자 확인 전 초안**이며 성과·수치·기여를 생성하지 않습니다.

MCP 미연결 채팅에는 검토된 Markdown을 사용자가 허용된 대상에 직접 전달할 수 있습니다. 모든 AI/앱에 자동 연결되지 않습니다. MCP로 비공개 대화를 명시적으로 읽으면 내용이 그 클라이언트에 전달되며, 클라우드 모델 처리 여부는 클라이언트 정책에 따릅니다. 새 외부 AI API, 업로드, 로그인, 정기 수집 기능은 추가하지 않았습니다.

실제 업무 대화를 넣기 전에는 회사의 보관·반출·AI 처리 허용 범위, 저장 위치와 접근 권한, 별도 백업, 첨부 원본 확보 범위, 익명화/공유 검토 책임을 정해야 합니다. 현재 일반 작업 노트는 기존 MCP 검색 대상이므로 거기에 비밀 정보를 옮기지 마세요.

## 검증

```powershell
python -B -m unittest discover -s tests
```

가상 JSON과 임시 vault만 사용합니다. 원본 무결성·분기/출처·변경 버전·재가져오기·서비스 ID 분리·입력 거절·수동 편집 보존·공유 검토/변조/오래된 상태 거절·프로세스 간 충돌·실제 stdio MCP·기존 기능 회귀를 검사합니다.
