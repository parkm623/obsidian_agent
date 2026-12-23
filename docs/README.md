# Obsidian Agent 사용 안내

[프로젝트 소개](../README.md) · [새 Windows PC로 옮기기](personal-cmd.md) · [설정 바꾸기](project-management.md) · [저장 상태 확인](reference.md#자동-저장-상태와-누락-확인)

## 로컬에서 시작하기

기존 Drive 보관함을 옮기려면 [개인용 PC 복원 안내](personal-cmd.md)를 먼저 확인하세요. 아래 절차는 소스에서 직접 실행할 때 사용합니다. 로컬 대화 보관에는 Google 계정이 필요 없습니다.

1. Python 3.11 이상을 준비하고 저장소 루트에서 의존성을 설치합니다.

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. 저장소 루트의 `obsidian_agent.toml`에 **기존 Obsidian 보관함**의 경로를 지정합니다. 설정 파일이 있으면 경로만 확인하세요.

   ```toml
   vault_path = "C:/Notes/MyVault"
   ```

3. AI 앱에서 로컬 MCP 서버를 추가합니다. 이름은 `obsidian_agent`, 실행 명령은 위에서 사용한 Python의 절대 경로, 인수는 `server.py`의 절대 경로입니다. 아래는 Windows에서 두 경로를 확인하는 명령입니다.

   ```powershell
   python -c "import sys; print(sys.executable)"
   (Resolve-Path -LiteralPath .\server.py).Path
   ```

   각 앱이 같은 보관함을 보는지 `get_system_status`로 확인합니다. 별도 설정 파일은 `OBSIDIAN_AGENT_CONFIG`로 지정합니다. `OBSIDIAN_VAULT_PATH` 환경 변수가 있으면 그 경로가 우선합니다.

4. 기록하려는 프로젝트에서 **“이 프로젝트를 옵시디언에 백업해 줘”**라고 요청합니다. 기존 Drive 자동 백업 정책이 적용되는 보관함은 새 프로젝트가 백업 대상에 포함될 수 있습니다. [프로젝트별 설정](project-management.md)에서 전송 범위를 확인하세요.

   - **Codex·Claude Code**는 [작업 폴더 등록과 훅 설치](recording.md#최초-등록)를 확인합니다.
   - **Claude Desktop**은 [프로젝트 식별](mcp-chat.md#프로젝트-자동-식별)을 확인합니다. 앱이 프로젝트 정보를 전달하지 않으면 [프로젝트 지침 한 줄](claude-project-instructions.md)을 설정하세요.

5. 짧은 질문을 보내고 답변을 받은 뒤 **“이 프로젝트의 자동 저장 상태를 확인해 줘”**라고 요청합니다. [저장 대기와 원문 대조](daily-chat.md#저장-상태와-원문-대조)는 따로 확인합니다.

## 평소에 하는 일

| 하고 싶은 일 | 안내 |
| --- | --- |
| 등록한 프로젝트를 보고 설정 바꾸기 | [프로젝트 관리 노트](project-management.md) |
| 다른 AI에서 대화 이어가기 | [자동으로 참고하는 범위](daily-chat.md#새-채팅에서-자동으로-참고하는-범위) · [대화와 제목 연결](mcp-chat.md) |
| 특정 채팅만 골라 검색하기 | [그룹과 고정 번호](project-groups.md) · [검색 결과 앞뒤 읽기](project-groups.md#그룹에서-메시지와-앞뒤-문맥-찾기) |
| 이전 대화 가져오기 | [Claude 내보내기 파일](claude-export.md) · [선택한 대화 텍스트](mcp-chat.md#zip-없이-과거-대화-가져오기) |
| 저장을 멈추거나 다시 시작하기 | [프로젝트 중지와 재개](recording.md#중지와-재개) |

## 백업과 복원

| 보유한 자료 또는 목적 | 안내 |
| --- | --- |
| 기존 개인용 Drive 동기화 폴더 | [새 Windows PC에서 CMD 하나로 복원](personal-cmd.md) |
| 여러 PC 사이에 변경 사항 전달 | [대화와 설정 동기화](drive-sync.md) · [노트와 첨부파일 동기화](note-sync.md) |
| 별도 시점의 사본 보관 | [Drive 예약 백업과 검증](google-drive-backup.md) · [ZIP에서 복원](new-pc-restore.md) |
| 그룹이나 채팅 번호만 옮기기 | [그룹 설정과 고정 번호 복원](project-groups.md#그룹-설정-백업과-복원) |
| 기존 개인용 EXE 또는 앱 등록 파일 | [Install-Personal.cmd 사용법](windows-setup.md) |

## 개발과 운영

[원문 보관 원칙](project-direction.md) · [MCP 도구와 CLI](reference.md) · [여러 AI 앱 연결](shared-work-clients.md) · [AI 공통 작업 규칙](agent-workflow.md) · [다중 사용자용 설치 테스트](public-setup.md)
