# 새 PC에서 Google Drive 백업 복원

이미 양방향 Drive 동기화가 켜져 있다면 [Windows용 개인 설치 파일](windows-setup.md)로 최신 대화와 노트까지 가져올 수 있습니다. 이 문서는 별도의 ZIP 백업을 사용하는 경로를 설명합니다.

복원 후에도 여러 PC에서 새 대화와 설정을 주고받으려면 [양방향 동기화](drive-sync.md)를 추가로 설정한다. 최초 복원과 동기화는 서로 다른 폴더와 인증 파일을 사용한다.

이 기능을 켜면 새 PC에 보관소를 처음 만들 때 한 번 복원한다. Codex와 Claude가 같은 설정 파일과 보관소를 쓰면 한 번만 준비하면 된다. 채팅을 다시 고르거나 그룹을 다시 만들 필요가 없다.

**먼저 확인할 점**은 Drive의 백업 범위다. 지정한 폴더에서 프로젝트별 최신 ZIP을 모두 가져온다. 다른 사람의 백업이나 다른 보관소의 ZIP이 섞이지 않은 신뢰할 수 있는 전용 폴더를 사용한다. 해시 비교는 손상과 전송 오류를 판별하며 백업 작성자의 신원을 증명하지 않는다.

## 1. 새 PC에서 한 번 준비하기

1. Python 3.11 이상에서 저장소 루트로 이동하고 `python -m pip install ".[drive]"`를 실행한다.
2. [Google의 데스크톱 앱 설정 절차](https://developers.google.com/workspace/drive/api/quickstart/python)에 따라 Drive API를 사용 설정한 데스크톱 OAuth 클라이언트의 JSON을 준비한다. 같은 앱의 클라이언트 파일이 있으면 재사용할 수 있다. PC에서 로그인한 계정이 지정한 백업 폴더를 읽을 수 있어야 한다.
3. 예시의 `C:/Users/me/Private`를 본인만 접근할 수 있는 기존 폴더로 바꾼다. 설정과 인증 파일은 보관소, 저장소, 동기화 폴더 밖에 둔다. `drive-token.json`은 첫 승인 때 새로 만들어진다.
4. Obsidian에서 새 보관소를 열기 전에 아래 설정을 저장한다. `vault_path`는 아직 없거나 **완전히 비어 있는** 새 로컬 폴더의 절대 경로여야 한다. 이미 `.obsidian`이 있으면 기존 보관소로 간주한다.

`C:/Users/me/Private/obsidian_agent.toml` 예시

```toml
vault_path = "D:/Notes/ai-vault"

[drive_restore]
enabled = true
folder_id = "REPLACE_WITH_BACKUP_FOLDER_ID"

# 새 PC에서 이미 사용하는 작업 폴더만 지정한다. 필요 없으면 이 부분을 생략한다.
# [drive_restore.project_roots]
# "00000000-0000-0000-0000-000000000000" = "D:/Code/my-project"
```

`folder_id`에는 Drive 폴더 URL의 `/folders/` 다음에 오는 ID만 넣는다. 환경 변수 `OBSIDIAN_VAULT_PATH`가 지정되어 있으면 그 경로가 우선한다. 사용하지 않는 이전 값이 남아 있지 않은지 확인한다.

## 2. 승인과 복원을 한 번에 실행하기

PowerShell에서 다음과 같이 실행한다. 설치한 Python과 같은 환경을 사용한다.

```powershell
$env:OBSIDIAN_AGENT_CONFIG = 'C:\Users\me\Private\obsidian_agent.toml'
$env:OBSIDIAN_AGENT_DRIVE_CLIENT_FILE = 'C:\Users\me\Private\desktop-client.json'
$env:OBSIDIAN_AGENT_DRIVE_TOKEN_FILE = 'C:\Users\me\Private\drive-token.json'
python -m obsidian_agent.drive_restore --authorize
```

Google 로그인 창에서 동의하면 복원이 이어진다. [Google의 읽기 전용 권한](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)인 `drive.readonly`는 계정의 Drive 파일 전체를 읽고 다운로드할 수 있는 권한이다. 복원 코드는 지정한 폴더 바로 아래의 백업만 조회하고 내려받는다. 이 경로에서는 업로드나 삭제를 수행하지 않는다. 채팅 앱에 연결된 Drive 로그인은 로컬 MCP의 인증 파일로 전달되지 않는다.

MCP 첫 실행에 복원하려면 위의 마지막 명령 대신 `python -m obsidian_agent.restore_drive authorize`로 승인만 한다. 각 클라이언트의 MCP 실행 환경에 `OBSIDIAN_AGENT_CONFIG`와 `OBSIDIAN_AGENT_DRIVE_TOKEN_FILE`을 같은 절대 경로로 지정한다. 위 PowerShell의 환경 변수는 해당 세션과 그 자식 프로세스에만 적용된다. 최초 한 클라이언트에서 `python server.py` 또는 설치된 `obsidian-agent`를 인수 없이 실행하면 서버 초기화 전에 복원한다. 대용량 보관소는 클라이언트 시작 제한 시간을 넘길 수 있으므로 한 번에 승인과 복원을 마치는 방법을 권장한다.

이미 이 기기에서 승인했다면 `python -m obsidian_agent.drive_restore`로 빈 경로에 복원할 수 있다. 이 수동 명령은 `enabled` 여부와 관계없이 실행된다. 자동 복원은 기본적으로 꺼져 있다. 별도 관리하는 단기 액세스 토큰이 있다면 `OBSIDIAN_AGENT_DRIVE_ACCESS_TOKEN`이 토큰 파일보다 우선하며 직접 제공한 토큰은 갱신하지 않는다.

## 3. 복원 결과와 작업 폴더 확인하기

- `.obsidian_agent/drive-restore.json`에는 프로젝트별 ZIP 이름, 적용한 그룹 파일, 검증한 기록·메시지 링크 수, 고정 번호 수, 복원 당시 연결하지 않은 작업 폴더의 프로젝트 ID가 남는다.
- 기존 PC에서 사용한 절대 경로는 자동으로 연결하지 않는다. `python -m obsidian_agent.drive_restore --list`로 승인한 Drive 폴더의 프로젝트 ID와 최신 파일명을 확인할 수 있다. 프로젝트 이름과 ID는 복원된 보관소의 `.obsidian_agent/projects.json`에도 있다.
- 복원 후 작업 폴더를 연결하려면 위의 `[drive_restore.project_roots]`에 실제 프로젝트 ID와 새 로컬 폴더를 적고 `python -m obsidian_agent.drive_restore --bind-roots`를 실행한다. 이 명령은 복원 시 연결하지 않은 작업 폴더만 등록한다. Drive에 접속하거나 채팅을 다시 가져오지 않는다. 프로젝트 경로끼리 또는 보관소 경로와 겹치면 중단한다.
- 복원이 끝나면 해당 폴더를 Obsidian에서 연다. 프로젝트별 원문과 등록 정보, 기본 검색 그룹, 개별 채팅 선택, 고정 번호가 복원된다. 백업이 없는 프로젝트나 사라진 채팅의 번호도 번호표에 남아 있으면 다른 항목에 배정하지 않는다. 기존 검색 결과의 유효성 검사용 버전과 로컬 인덱스는 새로 만든다.
- 구형 ZIP에 빠져 있는 서비스별 프로젝트 연결과 Drive 기본 정책은 추정하지 않는다. 결과의 `legacy_project_ids`, `daily_policy_restored`, `drive_policy_restored`, `numbers_included`를 확인한다. 원래 서비스 식별 정보가 필요한 경우 새 형식으로 [백업](google-drive-backup.md)을 완료한 뒤 빈 경로에 복원한다. v1 그룹 파일에는 번호표가 없다.
- PC 전용 훅, OAuth 인증, 클라이언트 설치 상태와 백업 예약 작업은 복사하지 않는다. 기존 PC의 예약은 그대로 유지된다. 새 PC에서 예약을 두 개 만들 필요가 없다.

## 실패와 재시도

프로젝트별 파일명은 `obsidian-<프로젝트 UUID>-YYYY-MM-DD-HHmm.zip`이고 그룹 파일명은 `obsidian-group-settings-<SHA256>.json`이다. ZIP의 그룹 해시를 우선 사용하며, 그 이후에 그룹만 새로 업로드했다면 더 최근의 그룹 파일을 검증한다. 구형 ZIP은 수정 시각이 가장 최근인 그룹 파일을 확인한다. 최신 후보가 중복되거나 필수 파일이 없으면 중단한다. 그룹에서 선택한 채팅을 찾지 못해도 해당 범위를 임의로 넓히지 않는다.

다운로드와 검증은 대상 폴더와 같은 드라이브의 임시 폴더에서 진행한다. Drive 파일 크기와 SHA-256, ZIP 내부 목록과 해시, 원문·영수증, 메시지 링크, 그룹·번호 대응표를 확인한 뒤에만 완성된 보관소를 배치한다. 저장 도중 로컬 파일이 생기거나 원격 백업이 바뀌면 작업을 중단한다.

인터넷 연결이 끊기면 복원 시도가 종료된다. 연결이 돌아온 후 MCP를 다시 시작하거나 복원 명령을 다시 실행한다. 기존 보관소가 있으면 자동 복원은 인증과 네트워크 호출을 건너뛴다. 새 상주 프로세스, 주기적인 연결 확인, 기기 간 실시간 동기화는 없다.
