> 과거 구현 참고용입니다. 아래 도구·명령은 현재 실행 안내가 아닙니다. 현재 안내는 [프로젝트 기록](recording.md)을 따릅니다.

# 로컬 훅 활성화와 실제 가상 시험 결과

2026-10-08. 사용자가 승인한 `obsidian_agent` 한 프로젝트 범위로 활성화했습니다. **Codex CLI 0.160.1과 Claude Code 2.1.272의 실제 로컬 세션 훅을 시험했습니다.** 직접 어댑터에 가상 JSON만 전달한 이전 단위 테스트와 구분됩니다. 두 클라이언트 플래그와 전역 enabled는 true입니다.

## 활성 설정

- 프로젝트: `C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent` 및 그 하위 cwd.
- vault: `C:/Users/minso/Desktop/Min/Dev/github/ai-vault`.
- 전용 영역: `projects/obsidian-agent-pilot`.
- Codex: 저장소 `.codex/hooks.json`.
- Claude Code: 저장소 `.claude/settings.local.json`.
- 어댑터 설정: 저장소 `pilot/config.json`의 enabled=true, clients.codex=true, clients.claude=true.
- 이벤트: SessionStart(matcher `startup|resume|clear|compact`), UserPromptSubmit, Stop. command 유형, timeout 15초. Codex 앞 두 이벤트는 additionalContextLimit 3000.

정확한 명령은 다음과 같습니다.

```text
C:/Users/minso/AppData/Local/Python/pythoncore-3.14-64/python.exe -B C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot_hook.py --config C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot/config.json --client codex
C:/Users/minso/AppData/Local/Python/pythoncore-3.14-64/python.exe -B C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot_hook.py --config C:/Users/minso/Desktop/Min/Dev/github/obsidian_agent/pilot/config.json --client claude
```

두 설정 파일은 설치 전에 없었습니다. 다른 설정은 보존했고, 비활성 어댑터 설정 원본과 설치 내역을 `C:/Users/minso/Documents/Codex/2026-10-07/task/pilot-activation/`의 `config.before.json`, `receipt.json`에 보관했습니다. Codex의 정상 `/hooks` 화면에서 프로젝트 명령을 확인한 뒤 세 훅을 신뢰했습니다. 신뢰/샌드박스 우회 옵션, 새 MCP 권한, API 키 설정은 사용하지 않았습니다. Claude는 정상 로컬 세션 시작 후 시험했으며 이전에 거절된 설치 파일을 읽지 않았습니다. 버전은 정상 `claude --version` 명령으로 확인했습니다.

## 실제 시험

| 순서 | 실제 실행 | 확인 |
|---|---|---|
| 1 | 새 Codex exec 세션 | 질문에 넣지 않은 무작위 전용 목표 식별자를 자동 맥락으로 읽음 |
| 2 | 새 Claude Code print 세션 | 같은 목표 식별자와 앞선 Codex 답변 식별자를 읽음 |
| 3 | 새 Codex exec 세션 | 앞선 Claude 답변 식별자와 한글 목표를 읽음 |
| 4 | 새 Claude Code print 세션 | 최신 Codex 답변 식별자와 한글 목표를 읽음 |

네 세션 모두 SessionStart, UserPromptSubmit, Stop을 기록했습니다. 전용 DB에 이벤트 12개·미검증 답변 4개가 있고 원본 바이트의 SHA-256 및 SQLite integrity_check가 통과했습니다. 각 Stop 본문은 실제 모델 응답과 일치합니다. 질문에는 무작위 목표 식별자를 넣지 않았습니다. 정식 작업 노트 해시는 훅 실행 전후 동일합니다. 실제 도구 호출은 없었으며 Claude의 tools 목록은 비어 있었습니다.

Codex는 정상 설치 설정과 read-only sandbox, ephemeral 세션으로 시험했습니다. Claude는 프로젝트/로컬 설정만 로드하고 외부 MCP와 모델 도구를 끈 새 세션으로 시험했습니다. 기존 대화나 전사 파일을 열지 않았습니다. 이 결과는 이 PC의 로컬 CLI 세션에서 검증한 것으로, 일반 ChatGPT/Claude 웹 채팅이나 클라우드 실행 환경의 자동 연결을 의미하지 않습니다.

초기 Codex 시험에서 `--ignore-user-config`를 사용했을 때는 맥락이 없고 이벤트도 생성되지 않았습니다. 정상 설치 설정을 사용하는 실행으로 전환한 뒤 성공했습니다. 최초 Claude 로그 수집은 PowerShell 문자 디코딩 때문에 훅 응답 두 줄이 손상됐습니다. 이벤트 DB 원본은 유효했고, UTF-8로 명시한 최종 Claude 시험에서 세 훅 성공 응답과 한글 전달을 다시 검증했습니다.

마지막 Claude 응답은 목표·최근 답변을 읽었지만 요청된 반복 출력 일부를 의심스러운 지시로 판단해 거절했습니다. **자동 맥락 전달과 저장은 검증했지만, 모델의 해석·지시 이행을 보장하지 않습니다.**

검증 결과: `C:/Users/minso/Documents/Codex/2026-10-07/task/pilot-activation/verified-live-report.json`. 같은 폴더의 `codex-two-runtime.jsonl`, `claude-one-runtime.jsonl`, `codex-crossback-runtime.jsonl`, `claude-unicode-runtime.jsonl`은 이번 합성 시험 실행 출력입니다. 과거 세션 전사 파일이 아닙니다. 전체 단위/통합 회귀 검증은 활성화 전 221개 통과 기록을 유지하며, 활성화 과정에서는 어댑터 코드를 바꾸지 않았습니다.

## 자동 연속성의 범위

시작/입력 때 공통 작업 노트의 주요 항목과 최근 답변 최대 3개·각 600자 발췌를 주입합니다. 받은 prompt·마지막 답변·이벤트 메타데이터는 전용 `.obsidian_agent/hook-pilot/events.sqlite3`에 보관합니다. 새 맥락은 다음 입력 경계에서 반영됩니다. 원본 이벤트가 클라이언트에서 누락되면 소급 복구하지 않습니다.

전체 대화·중간 답변·도구 로그·첨부·과거 세션은 백업하지 않습니다. 자동 요약이나 작업 노트 갱신, 사용자 prompt의 다음 AI 재주입은 구현하지 않았습니다. AI 답변을 확인된 사실이나 성과로 승격하지 않습니다. 턴 ID 없는 Claude 재전송 중복은 남을 수 있습니다. 상세 제한은 [파일럿 설계](hook-pilot.md)를 참고하세요.

전용 `작업 현황.md`는 자동 변경이 없음을 검사한 **정적 합성 시험 자료**로 그대로 남겼습니다. 그 안의 초기 시험 상태를 최신 운영 결과로 해석하면 안 됩니다. 실제 업무 목표·결정·현재 상태의 유지에는 기존 공통 작업 프로토콜이 필요합니다.

## 중지와 롤백

1. 저장소 `pilot/config.json`에서 enabled=false로 설정합니다. 한 클라이언트만 중지하려면 해당 clients 플래그만 false로 설정합니다. 실행 중인 훅은 완료될 수 있습니다.
2. 실행 중 훅이 끝난 뒤 `.codex/hooks.json`과 `.claude/settings.local.json`에서 위 정확한 명령을 실행하는 세 이벤트 항목만 제거합니다. 그 사이 추가된 다른 설정은 보존합니다. 이 파일럿 항목만 있고 원래 파일이 없었다면 두 파일 자체를 제거해도 됩니다.
3. Codex `/hooks`에서 목록을 확인하고 클라이언트를 다시 시작합니다. 프로젝트 밖의 설정·전역 훅은 변경하지 않습니다.
4. 전용 DB·시험 문서는 보존합니다. 자료 삭제는 별도 요청이 있을 때만 수행합니다.

현재 두 클라이언트는 활성 상태입니다. 설치·Git push·원격 호스팅·VDI 접근·다른 프로젝트 수집은 수행하지 않았습니다.
