# 프로젝트 그룹과 개별 채팅 선택

Claude와 Codex의 프로젝트 구성이 달라도 등록된 프로젝트에서 필요한 대화만 한 그룹으로 묶어 읽을 수 있습니다. 예를 들어 “Codex 개발 프로젝트 전체와 Claude 업무 프로젝트의 정산 채팅만 ‘정산 개발’ 그룹으로 묶어 줘”라고 지정합니다. 같은 프로젝트나 채팅을 여러 그룹에 넣을 수 있습니다.

| 사용 방식 | 검색 범위 |
| --- | --- |
| 새 채팅에서 자동 참고 | 현재 프로젝트 전체와 기본 검색 그룹에 직접 연결한 다른 프로젝트의 범위 |
| 그룹 이름을 지정해 검색 | 그 그룹에 포함된 프로젝트 또는 선택한 채팅만 |

그룹은 대화를 복사하지 않습니다. 그룹을 편집하거나 삭제해도 대화 원문, 노트, 수집 설정과 백업 대상은 그대로 유지됩니다.

[채팅 선택](#obsidian에서-그룹-관리하기) · [메시지 검색](#그룹에서-메시지와-앞뒤-문맥-찾기) · [백업과 복원](#그룹-설정-백업과-복원)

## 고정 번호와 기본 검색 그룹

**고정 번호**는 프로젝트 번호와 그 안의 채팅 번호를 함께 씁니다. `1-8`은 1번 프로젝트의 8번 원본 채팅입니다. 다른 프로젝트의 8번과 구분하려면 두 번호를 함께 알려 주세요. 같은 Vault를 연결한 Claude와 Codex에서 이 번호를 공유합니다.

첫 조회 또는 관리 노트 갱신 때 프로젝트는 등록 순서대로, 채팅은 프로젝트별로 번호를 배정합니다. 새 항목은 다음 빈 번호를 받습니다. 제목, 마지막 수신일, 표시 순서가 달라져도 기존 번호는 유지하며 사라진 번호를 재사용하지 않습니다. `.obsidian_agent/display-numbers.json`에는 ID와 번호 대응표 및 검증값만 기록합니다. 그룹 설정을 별도로 옮길 때는 새 PC에 프로젝트와 원문을 복원한 뒤 **첫 목록 조회 전에** [그룹 설정과 고정 번호를 함께 복원](#그룹-설정-백업과-복원)하세요.

**새 채팅의 자동 참고**는 등록된 현재 프로젝트의 모든 채팅을 대상으로 합니다. 기본 그룹에 현재 프로젝트의 채팅 세 개만 골라 두어도 이후에 생긴 채팅까지 자동으로 검색합니다. 그룹 조회 도구로 그 그룹을 직접 검색하면 선택한 세 개만 조회합니다.

다른 프로젝트를 자동으로 참고하려면 현재 프로젝트와 함께 그룹에 넣고 그 그룹을 현재 프로젝트의 기본 검색 그룹으로 지정합니다. 외부 프로젝트는 `selected`로 고른 채팅 또는 `all`로 지정한 전체 채팅만 허용합니다. 기본 그룹을 해제하면 이후 자동 조회는 현재 프로젝트 안에서만 이루어집니다.

<details>
<summary>MCP와 CLI로 그룹 만들기 및 변경하기</summary>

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

그룹 정보는 Vault의 `.obsidian_agent/project-groups.json`에 본문 없이 별도로 저장합니다. 개별 프로젝트 백업 ZIP에는 해당 프로젝트 전체가 들어가며 그룹 설정은 포함되지 않습니다.

</details>

## Obsidian에서 그룹 관리하기

MCP 서버를 재연결한 뒤 **“옵시디언 그룹 관리 노트에 1번과 3번 프로젝트의 전체 채팅 체크박스를 보여 줘”**라고 요청합니다. Obsidian에서 `프로젝트 그룹/그룹 관리.md`를 엽니다. 별도 플러그인은 필요 없습니다.

1. **새 그룹**은 `- 새 그룹 이름` 뒤에 한 칸 띄우고 이름을 적습니다. **기존 그룹**에 추가할 때는 새 이름을 비워 두고 ‘채팅 선택’에서 `추가할 그룹` 하나를 체크합니다.
2. 프로젝트별 목록에서 원하는 채팅을 체크합니다. 여러 프로젝트에서 한 번에 고를 수 있습니다. **이 프로젝트의 현재 목록 모두 선택**은 노트에 표시된 채팅만 추가합니다. 앞으로 들어올 새 채팅까지 포함하려면 프로젝트 전체 모드인 `all`을 요청합니다.
3. **“그룹 노트 변경 사항을 미리 보여 줘”**라고 요청합니다. 적용할 내용을 확인하고 **“미리 본 변경 사항을 적용해 줘”**라고 요청하면 설정과 관리 노트가 갱신됩니다. 노트를 저장하는 것만으로 설정이 바뀌지는 않습니다.

그룹 제목은 `##` 뒤에서 고칩니다. 그룹에 있는 프로젝트나 채팅을 빼려면 상단 구성의 체크를 해제하세요. 마지막 채팅을 빼면 해당 프로젝트도 그룹에서 빠집니다. 기본 그룹을 바꿀 때는 이전 체크를 해제하고 새 그룹에 체크합니다. 그룹 삭제는 해당 그룹의 `그룹 삭제`만 체크합니다. 같은 그룹에서 제거와 추가는 따로 적용합니다.

체크박스 목록은 노트를 갱신한 시점의 원본 채팅입니다. 제목을 수집하지 못한 경우 첫 메시지를 노출하지 않고 ‘제목 미수집’과 번호를 표시합니다. 새 채팅이 필요하면 작성 중인 변경을 먼저 적용하거나 되돌린 다음 갱신을 요청하세요. 이름이나 번호 뒤의 숨은 표시는 편집하지 마세요. 목록을 숨겨도 이전 관리 노트 사본에는 채팅 제목이 남을 수 있습니다.

<details>
<summary>도구 인자, PowerShell 예시와 직접 편집 방법</summary>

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

</details>

## 그룹에서 메시지와 앞뒤 문맥 찾기

“정산 개발 그룹에서 `DEMOAPI-129`를 찾아서 앞뒤 두 발화씩 원문으로 보여 줘”처럼 요청합니다. 오래된 대화도 수집된 범위에서 찾습니다. 제목이나 개인 메모는 검색하지 않습니다.

<details>
<summary>MCP와 CLI 검색 예시, 결과 해석 및 조회 한도</summary>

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

</details>

## 그룹 설정 백업과 복원

“그룹 설정과 고정 번호를 한 파일로 백업해 줘”라고 요청합니다. 수동 내보내기는 번호표가 있을 때 **그룹 설정과 고정 번호를 하나의 JSON 파일**로 저장합니다. 기존 프로젝트별 대화 ZIP은 별도로 보존하세요. 통합 백업으로 프로젝트를 새로 등록하거나 대화 본문을 복원할 수는 없습니다.

| 백업에 담기는 정보 | 범위 |
|---|---|
| 그룹 설정 | 그룹 이름과 ID, 프로젝트별 기본 그룹, 전체·개별 채팅 선택과 원본 식별 정보 |
| 고정 번호 | Vault에서 발급한 모든 프로젝트·채팅 ID와 번호의 대응표. 그룹에 없는 채팅과 사라진 항목의 예약 번호도 포함 |
| 제외 항목 | 채팅 제목·본문, 첨부, 개인 메모, 관리 노트, 프로젝트 등록 및 Drive 정책 |

백업만으로 새 번호를 발급하지 않습니다. 번호표가 없거나 `include_numbers=false`이면 그룹 전용 v1 파일을 만듭니다. 번호표만 존재할 때는 v2 파일에 번호만 담아 기존 그룹을 유지합니다. 통합 백업 도중 손상된 번호표를 발견하면 저장을 중단합니다.

Drive 예약은 승인된 범위를 따릅니다. 기존 명령은 그룹 설정만 처리합니다. 번호까지 포함하도록 지정한 예약은 `--include-numbers`를 사용하며 번호만 바뀌어도 새 검증이 필요합니다. [자동 백업 절차와 상태 확인](google-drive-backup.md#그룹-설정-자동-백업)을 참고하세요.

예를 들어 “그룹 설정을 `D:/Backups/groups-20261217.json`에 백업해 줘”라고 요청합니다. 복원할 때는 먼저 “이 파일로 복원하면 어떤 그룹과 기본값이 바뀌는지 보여 줘”라고 요청합니다.

1. 새 Vault에서는 그룹이 참조하는 프로젝트와 원문을 먼저 복원합니다. 해당 프로젝트 ID가 없거나 선택한 채팅이 사라지거나 합쳐졌으면 복원을 중단합니다. 번호표에만 남은 ID는 예약 상태로 보존됩니다. 중지된 프로젝트는 계속 중지 상태입니다.
2. **그룹 설정은 전체 교체하고 고정 번호는 병합합니다.** 미리보기의 `groups_included`와 `numbers_included`로 적용 범위를 확인합니다. `number_changes`는 추가할 번호와 백업 이후 새로 발급되어 유지되는 번호 수를 보여 줍니다. 같은 ID에 다른 번호가 있거나 한 번호를 서로 다른 ID가 쓰면 `number_conflict`로 두 파일 모두 복원을 중단합니다. 구버전 v1 파일은 기존 번호를 건드리지 않습니다.
3. 미리보기에서 삭제될 그룹, 기본값, 경고와 차단 사유를 확인한 뒤 승인한 경우에만 적용합니다. 입력 파일이나 현재 설정이 바뀌면 다시 미리 봅니다. 그룹이 교체되면 이전 검색 결과와 페이지 커서가 만료됩니다. 그룹 관리 노트는 따로 갱신합니다.
4. 교체 전 정상 설정은 `.obsidian_agent/group-settings-backups/`에 보관합니다. `rollback_path`가 있으면 그 파일로 같은 미리보기·복원 절차를 진행할 수 있습니다. 이전 그룹으로 되돌려도 이미 발급된 번호는 재사용하지 않습니다.

현재 파일이 손상되면 미리보기에 `current_settings_invalid` 또는 `current_numbers_invalid` 경고가 표시됩니다. 해당 파일에 대해서는 기존 값과의 비교가 불가능합니다. 정상 백업으로 교체하면 기존 손상 파일을 `damaged_path` 또는 `damaged_numbers_path`에 바이트 그대로 남깁니다. 이 파일은 손상 상태를 보존하는 용도이며 복원 입력으로 사용할 수 없습니다. 백업 자체의 형식이나 체크섬이 잘못된 경우에는 복원하지 않습니다.

<details>
<summary>관리 노트와 백업 도구, JSON 인자</summary>

| 작업 | MCP | CLI |
|---|---|---|
| 관리 노트 만들기·갱신 | `refresh_group_note` | `group-note` |
| 노트 변경 확인·적용 | `preview_group_note_changes`, `apply_group_note_changes` | `group-note-preview`, `group-note-apply` |
| 그룹 설정과 고정 번호 내보내기 | `export_group_settings` | `group-export` |
| 전체 복원 미리보기·적용 | `preview_group_restore`, `restore_group_settings` | `group-restore-preview`, `group-restore` |

CLI에서는 `python server.py <명령> --input <인자 파일>`로 UTF-8 JSON을 전달합니다. `group-note`와 `group-note-preview`에는 인자가 필요 없습니다. 아래는 명령별 입력입니다. 인자 파일과 내보낼 백업 파일은 서로 다른 파일입니다.

| 명령 | JSON 인자 |
|---|---|
| `group-note-apply` | `{"preview_token":"<노트 변경 미리보기 토큰>"}` |
| `group-export` | `{"destination":"D:/Backups/groups-20261217.json"}` |
| `group-export` (그룹 전용) | `{"destination":"D:/Backups/groups-only.json","include_numbers":false}` |
| `group-restore-preview` | `{"source":"D:/Backups/groups-20261217.json"}` |
| `group-restore` | `{"source":"D:/Backups/groups-20261217.json","preview_token":"<복원 미리보기 토큰>"}` |

</details>

[전체 사용 안내](README.md)
