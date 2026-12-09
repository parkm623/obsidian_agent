> 과거 구현 참고용입니다. 아래 도구·명령은 현재 실행 안내가 아닙니다. 현재 안내는 [프로젝트 기록](recording.md)을 따릅니다.

# 한 프로젝트 자동 맥락 훅 — 설계와 승인 전 제안

> **개발 방향 변경 (2026-10-08):** 향후 기준은 [원문 보존 중심의 프로젝트 기준](project-direction.md)입니다. 최근 답변 전달 시험은 첫 단계의 일부이며, 사용자 입력 동시 전달·Obsidian 대화 기록 자동 생성·출처 연결 정리·별도 백업과 복구 검증의 완료를 뜻하지 않습니다. 아래 내용은 기존 파일럿의 범위를 설명합니다.

> **현재 상태:** 2026-10-08 사용자 승인 후 이 PC의 Codex 0.160.1·Claude Code 2.1.272에서 실제 훅을 검증하고 활성화했습니다. [설치된 설정·실제 시험·롤백](hook-pilot-activation.md)이 현재 상태의 기준입니다. 아래 비활성/미검증 표시는 승인 전 설계 기록입니다.

2026-10-08 승인 전 기록. 코드와 가상 검증을 제공하며 **실제 앱 훅은 아직 설치·실행하지 않았습니다.** `pilot/config.json`의 전역·클라이언트 스위치는 모두 false입니다. `pilot/*.proposed.json`은 앱이 자동으로 읽는 위치 밖에 있습니다. 기존 MCP 설정·권한은 변경하지 않습니다.

## 자동 동작과 한계

| 시점 | 저장 | 맥락 전달 |
|---|---|---|
| SessionStart | 이벤트 JSON 원본과 출처 | 공통 작업 주요 항목 + 최근 답변 발췌 |
| UserPromptSubmit | prompt를 포함한 이벤트 원본 | 최신 상태를 다시 읽어 주입 |
| Stop | last_assistant_message를 포함한 이벤트 원본 | 다음 시작/입력 시 최근 발췌에 반영 |

주입 대상 필드는 `goal`, `current_status`, `constraints`, `confirmed_decisions`, `verified_facts`, `ai_proposals`, `open_questions`, `next_steps`, `blockers`, `sources`입니다. 값이 있는 항목을 순서대로, 각 600자·값 전체 예산 3,600자까지 포함합니다. 최근 답변은 최대 3개, 각 600자입니다. 해시·버전·출처와 미검증 표시를 붙이며 전체는 8,000자 이내입니다. 긴 내용은 생략되고 Codex 출력 제한이 추가 적용될 수 있습니다.

**공통 작업 노트는 자동 갱신하지 않습니다.** 최신 prompt는 원본 이벤트에 보존하지만 다음 AI 맥락에 별도로 재주입하지 않습니다. 결정·성과·다음 행동을 자동 요약하거나 확정하지 않습니다. 공통 작업 최신화는 기존 `begin_work → checkpoint_work/update_work_context → handoff_work` 절차가 필요합니다. 사용자 의도의 장기 기억과 자동 요약까지 완성된 연속성 시스템은 아닙니다.

전체 대화, 중간 답변, 도구 로그, 첨부, 하위 에이전트 대화, 과거 세션은 수집하지 않습니다. `transcript_path`는 전달된 문자열로만 보존하며 파일을 열지 않습니다. 본문 누락은 불완전 기록으로 표시하고 전사 파일로 보충하지 않습니다. 누락 이벤트의 소급 복구도 없습니다. Stop 반복 방지 플래그가 켜진 이벤트는 제외합니다.

SQLite 트랜잭션으로 이벤트와 답변을 함께 반영합니다. 안정적인 턴 ID와 동일 바이트가 있으면 중복을 재사용합니다. 턴 ID 없는 Claude의 같은 prompt는 정상 반복과 재전송을 구별할 수 없어 모두 보존합니다. 이벤트 순서 기반 연결·재전송 중복의 한계가 있습니다. 다른 AI의 진행은 **다음 입력 경계**에서 반영하며 진행 중인 턴에는 즉시 전파하지 않습니다.

## 데이터 범위

- 프로젝트 cwd: `C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent` 및 그 하위.
- vault: `C:/Users/minso/Desktop/Min/Dev/github/ai-vault`.
- 읽기: `projects/obsidian-agent-pilot/작업 현황.md`, 같은 폴더의 brief.md 존재 확인.
- 쓰기: 같은 프로젝트의 `.obsidian_agent/hook-pilot/events.sqlite3`와 SQLite 부속 파일만.
- 저장: 최대 1 MiB 이벤트 원본 바이트, SHA-256, UTC 수신 시간, 클라이언트·세션·턴 메타데이터. Stop 답변은 `assistant_statement_unverified`로 별도 기록.

이벤트 JSON 전체를 보존하므로 추가 필드도 들어갑니다. 자동 익명화·암호화·보존기한은 없습니다. 어댑터는 외부 네트워크 호출을 하지 않지만, 주입된 내용은 연결된 AI 클라이언트와 모델에 전달됩니다. 앱 자체의 로그·출력 저장·클라우드 처리 정책은 별개입니다. 다른 vault 프로젝트·VDI·전사 파일·회사 대화를 탐색하지 않습니다.

전용 디렉터리·정식 작업 파일·DB의 링크/정션 우회를 거절합니다. 이 검사는 악의적인 동시 파일 변경이나 임의 payload를 작성하는 로컬 프로세스에 대한 OS 권한 격리·인증을 대신하지 않습니다.

## 검증과 설치 환경

`python -B -m unittest discover -s tests -v`로 전체 **221개**, 훅 전용 **21개**를 검증했습니다. 동시 초기화, 중복, 자식 프로세스 강제 종료 후 DB 복구, 출력 실패 후 재전달, 다른 프로젝트 제외, 파일 링크 우회 거절을 포함합니다. Windows에서 SQLite 임시 파일이 사라질 때 경로에 남는 확장 접두사도 동일 경로로 처리하며, 실제 다른 위치로 향하는 링크는 계속 거절합니다.

`python -B examples/hook_pilot_demo.py --output-dir C:/path/to/new-synthetic-output`는 새 가상 vault에서 별도 Python 프로세스에 이벤트 7개를 전달합니다. 미검증 답변 2개와 두 클라이언트 간 다음 입력의 맥락 갱신을 확인합니다. **실제 앱 콜백 테스트는 아닙니다.**

2026-10-08 현재 실행 중인 `C:/Users/minso/AppData/Local/OpenAI/Codex/bin/5ea220ae823df3d7/codex.exe --version` 결과는 **codex-cli 0.160.1**입니다. 이전 0.160.0 경로는 사라졌습니다. Claude Code는 앞선 설치 파일 읽기가 거절되어 버전 미확인입니다. 거절된 경로를 재시도·우회하지 않았고 Desktop 버전을 대신 사용하지 않았습니다. 두 앱 모두 실제 세션의 훅 수신·주입은 미검증입니다.

형식 근거: [Codex hooks](https://learn.chatgpt.com/docs/hooks), [Claude Code hooks](https://code.claude.com/docs/en/hooks). 문서상 지원과 설치된 앱에서의 성공은 별개입니다. 로컬 도구 실행 가능 여부만으로 현재 대화 환경의 라이프사이클 훅 지원을 판단하지 않습니다.

## 별도 승인을 받을 활성화 제안 — 아직 실행하지 않음

현재 설정:

```json
{
  "schema": 1,
  "enabled": false,
  "project_root": "C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent",
  "vault_root": "C:/Users/minso/Desktop/Min/Dev/github/ai-vault",
  "project_name": "obsidian-agent-pilot",
  "clients": {"codex": false, "claude": false}
}
```

승인 후에만 다음 목적지의 기존 설정에 제안 항목을 병합합니다. 전체 파일을 덮어쓰지 않습니다.

| 제안 파일 | 실제 설정 목적지 |
|---|---|
| `pilot/codex-hooks.proposed.json` | `C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/.codex/hooks.json` |
| `pilot/claude-settings.proposed.json` | `C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/.claude/settings.local.json` |

각 클라이언트의 정확한 명령:

```text
C:/Users/minso/AppData/Local/Python/pythoncore-3.14-64/python.exe -B C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot_hook.py --config C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot/config.json --client codex
C:/Users/minso/AppData/Local/Python/pythoncore-3.14-64/python.exe -B C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot_hook.py --config C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot/config.json --client claude
```

이벤트는 SessionStart(`startup|resume|clear|compact` matcher), UserPromptSubmit, Stop입니다. 모두 command 유형·timeout 15초이며 뒤 두 이벤트에는 matcher가 없습니다. Codex의 앞 두 이벤트에만 additionalContextLimit 3000을 지정합니다. 전체 JSON은 제안 파일에 있습니다.

활성화는 `pilot/config.json`의 enabled와 검증할 클라이언트 플래그를 true로 바꿉니다. 새 MCP 권한은 필요하지 않습니다. 정상 프로젝트/훅 신뢰 절차를 거치며 우회 옵션은 사용하지 않습니다. Claude Code 버전·기능 확인과 가상 내용의 실제 앱 콜백 테스트가 필요합니다.

전용 vault 프로젝트는 아직 없습니다. 승인된 초기 목표·상태로 한 번 생성해야 합니다. 직접 라이브러리 API를 사용할 때 생성 범위는 전용 폴더의 `brief.md`, `progress.md`, `playbook.md`, `decisions/.gitkeep`, `작업 현황.md` 및 vault 루트 `.obsidian_agent/work_locks` 잠금 파일입니다. 이 초기화도 승인 범위에 포함하며, 다른 프로젝트 초기화나 전체 인덱스 갱신은 포함하지 않습니다. 훅 자체는 초기화하지 않습니다.

## 중지와 롤백

1. enabled를 false로 바꿉니다. 이미 실행 중인 훅은 완료될 수 있습니다.
2. 실행 중 훅 종료 후 두 앱 설정에서 이번에 추가한 정확한 명령 항목만 제거하고 설정을 다시 불러옵니다.
3. 병합 직전 백업과 비교하되 다른 변경이 있다면 전체 복원 대신 이번 항목만 제거합니다.
4. 이벤트 DB와 전용 작업 문서는 보존합니다. 삭제는 별도 요청이 있을 때만 합니다.

현재 활성화·vault 초기화·실제 앱 훅 실행·MCP 권한 변경은 모두 수행하지 않았습니다.
