# Obsidian Agent

선택한 프로젝트의 AI 대화를 Obsidian에 모아 두는 MCP 서버입니다.
Codex에서 나눈 문답을 출처와 순서대로 읽고, Claude의 새 채팅에서 이어서 질문할 수 있습니다.

## 시작하기

| 상황 | 할 일 |
| --- | --- |
| 처음 사용합니다 | [로컬 설치와 프로젝트 등록](docs/README.md#로컬에서-시작하기) 안내에 따라 AI 앱을 연결합니다. |
| 다른 Windows PC에서 이어 씁니다 | [Install-Obsidian-Agent.cmd](Install-Obsidian-Agent.cmd)에서 **Download raw file**을 선택하고 [기존 Drive 보관함을 복원](docs/personal-cmd.md)합니다. |
| 이미 연결했습니다 | Obsidian의 [프로젝트 관리 노트](docs/project-management.md)에서 **자동 저장**과 **이전 대화 자동 참고**를 확인합니다. |

개인용 설치 파일은 Google 앱을 만든 계정만 사용할 수 있습니다. 다중 사용자용 설치 프로그램은 아직 테스트 중입니다.

## 새 채팅에서 이어서 묻기

개인 채팅이나 미등록 프로젝트에서는 등록 확인을 위한 도구도 자동 호출하지 않습니다. Codex와 Claude Code는 등록한 폴더의 훅을 사용합니다. Claude Desktop은 [연결한 프로젝트의 지침](docs/claude-project-instructions.md)으로 서비스와 프로젝트 ID만 먼저 확인한 뒤 질문을 전달합니다.

예를 들어 Codex에서 동기화 오류를 해결했다면 같은 프로젝트의 Claude 새 채팅에서 이렇게 물어보세요.

> 지난번에 동기화가 멈춘 원인이 뭐였고, 어떻게 해결했어?

일별 모드에서 **이전 대화 자동 참고**를 켜면 채팅마다 한국 시간 기준 하루 첫 질문에 관련 문답을 찾아 전달합니다.
같은 프로젝트의 모든 채팅이 검색 대상입니다. 다른 프로젝트는 [기본 검색 그룹](docs/project-groups.md)에 직접 연결한 범위만 참고합니다.

Obsidian의 **프로젝트.md**에서 대화 제목을 선택해 원문을 읽습니다. 개인 기록은 대화 노트의 **내 메모**에 적으세요. 대화를 자동으로 요약하거나 AI의 제안을 사용자 결정으로 기록하지 않습니다.

## 어디까지 저장되나요?

- **Codex**는 프로젝트에 설치한 훅이 전달하는 질문과 최종 답변을 저장합니다.
- **Claude Desktop**은 [프로젝트 연결과 도구 승인](docs/claude-project-instructions.md) 후 Claude가 전달하는 질문과 출력 예정 답변을 저장합니다.
- 저장 여부가 궁금하면 “이 프로젝트의 자동 저장 상태를 확인해 줘”라고 물어보세요. 서비스의 전체 대화나 첨부파일까지 수집됐는지는 별도로 확인해야 합니다.
- **Google Drive**는 선택 사항입니다. [여러 PC 동기화](docs/drive-sync.md)와 [예약 백업](docs/google-drive-backup.md)은 별개입니다. [일반 노트와 첨부파일](docs/note-sync.md)은 PC별로 동기화할 프로젝트를 선택합니다.

[사용 안내 전체 보기](docs/README.md) · [프로젝트 운영 원칙](docs/project-direction.md)
