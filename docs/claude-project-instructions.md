# Claude 프로젝트에 한 줄 설정하기

Claude Desktop에서는 [연결한 프로젝트](mcp-chat.md#프로젝트-자동-식별)에만 한 줄을 설정합니다. 개인 채팅과 다른 프로젝트에서는 등록 확인도 자동 실행하지 않습니다. Claude Code는 작업 폴더의 훅을 사용합니다.

기존 지침이 첫 호출에 `query`나 `new_chat=true`를 넣는다면 아래 절차로 교체하세요. 전역 지침에는 이 문구를 넣지 마세요.

1. 현재 Claude 프로젝트 주소에서 `/project/` 다음의 고유 ID를 확인합니다. 사용자 선택으로 연결한 `source_project`와 같아야 합니다. 채팅 주소의 `/chat/` 뒤에 있는 값은 별개의 ID입니다.
2. 해당 Obsidian 프로젝트에서 `get_project_recording_guide(project_id)`를 호출합니다. `project_bootstraps.claude` 한 줄만 복사합니다. 이 필드가 없으면 일별 모드와 서비스 연결, 중지 여부를 확인합니다. 이름이 비슷한 다른 프로젝트의 문구를 사용하지 않습니다.
3. Claude 프로젝트의 **지침 편집**에서 기존 Obsidian 연동 문구를 보관하고 해당 부분만 새 한 줄로 바꿉니다. 다른 지침은 그대로 둡니다. 프로젝트 ID는 비밀번호가 아니며 복사된 문구의 실제 설치 위치를 서버에서 확인할 수 없으므로 해당 프로젝트에서만 사용합니다.
4. 서버를 다시 연결한 뒤 새 채팅에서 이전 결정에 관해 질문합니다. **Resolve recording project**의 첫 호출에는 `service`와 `source_project`만 있어야 합니다. `resolved=true`이고 등록된 프로젝트가 일치할 때만 다음 호출에 질문을 전달합니다. 참고할 문답이 있으면 두 번째 응답의 `text`에 발췌가 들어옵니다.
5. 개인 채팅에서는 Obsidian 도구가 자동으로 호출되지 않는지 확인합니다. 연결 해제·중지 시에는 프로젝트의 한 줄도 제거하세요. 남은 문구는 ID 확인을 시도할 수 있습니다. 프로젝트 지침을 읽지 못하는 앱에서는 자동 연동을 건너뜁니다.

## 일별 맥락 조회와 매 문답 저장

기존 한 줄을 그대로 사용합니다. 서버 업데이트 후 Claude Desktop의 MCP를 다시 연결하고 같은 프로젝트에서 새 채팅을 시작합니다. 사용자가 연결한 Claude 프로젝트가 활성 상태이고 MCP 대화 기록이 설정돼 있어야 합니다. `get_project_recording_guide`의 `per_turn_services`에서 `claude`를 확인합니다. 기록 설정이 없는 경우 사용자가 선택한 프로젝트에 한해 `configure_project_chat`으로 활성화할 수 있습니다.

1. 첫 질문의 `resolve_recording_project` 결과에서 `cadence=daily`, `capture_cadence=per_turn`과 `relay_required=true`를 확인합니다. 하루 첫 질문의 검색과 매번 하는 저장은 주기가 다릅니다. 조회만으로는 문답이 저장되지 않습니다.
2. 첫 질문부터 매번 Claude가 `sync_project_chat`으로 사용자 입력을 보내고 출력 직전에 `save_project_reply`로 최종 작성본을 보냅니다. 두 호출의 `conversation_key`에는 응답의 **relay_key**를 사용합니다. 조회용 `ctx-` 키와 저장용 키 모두 Claude의 실제 채팅 ID로 사용할 수 없습니다.
3. 두 호출 모두 `saved=true`이면 전달된 본문을 보존했습니다. `notes_updated=true`이면 노트도 반영됐습니다. `drive_sync.status=synced`이면 해당 수신 기록이 Drive 동기화 목록과 일치합니다. `pending`이면 다음 저장이나 연결 시 다시 시도합니다. `disabled` 또는 `not_enrolled`이면 전송되지 않습니다. 별도 ZIP 백업은 기존 일정을 따릅니다.
4. 다음 질문에서 직전 답변을 볼 수 있으면 Claude가 실제 표시된 본문을 함께 보냅니다. 작성본과 다른 경우 두 버전을 보존합니다. 원문 수집 때 채팅 주소와 문답 경계가 확인되면 같은 내용은 건너뜁니다. 주소가 없고 같은 문답이 발견되면 실제 채팅을 확인한 뒤 연결합니다.

도구 사용 승인 창이 나타날 수 있습니다. Claude가 도구를 호출하지 않거나 권한이 거부되면 해당 본문을 받지 못합니다. 마지막 답변은 출력 전 작성본만 남을 수 있습니다. 실제 서비스 원문과 첨부까지 수집했는지는 [일별 수집 절차](daily-chat.md)에 따라 별도로 확인합니다.

매 입력마다 대화를 전달하는 설치에서는 기존 `chat_setup.instructions` 또는 `configure_project_chat`의 `instructions`를 사용합니다.
