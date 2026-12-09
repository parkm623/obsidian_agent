# Claude Desktop Chat 수집기 (실험적)

**2026-10-15 폐기된 수집 방식의 이력입니다.** 현재 사용자 결정은 [MCP만 사용](mcp-chat.md)하는 것입니다. 아래 실험을 재개하거나 브라우저 확장·보조 탭 설치를 요청하지 않습니다.

**2026-10-14 실제 앱 시험 결과:** 설치된 Windows Claude `2.37337.1.0`은 디버깅 옵션이 있으면 시작을 거부하고 종료 코드 1로 끝난다. 앱 내부의 명시적 실행 검사와 실제 실행 결과가 일치했다. **아래 CDP 수집기는 이 배포판에서 사용할 수 없다.** Claude는 일반 실행으로 복구했으며 실제 수집은 활성화하지 않았다. 아래 실행 명령은 시험 구현의 인터페이스 기록이며 현재 설치 앱의 사용 가능한 설치 절차가 아니다. [실제 연결 시험 기록](../review/claude-desktop-chat-live-connect.json)

현재 구현은 **앱이 받은 대화 상세 JSON 응답의 원문 보존**이다. 전체 대화 자동 백업·매 답변 자동 수집·자동 맥락 복원은 아직 아니다. 원문 수집 경로와 실제 Claude 앱 응답의 호환성을 검증하기 위한 1차 구현이다.

## 공식 Desktop Chat 연결 확인 (2026-10-14)

Windows Store판의 실제 `claude_desktop_config.json`에 기존 `obsidian_agent` stdio MCP를 등록하고 정상 재시작했다. 기존 설정은 같은 폴더에 시각이 붙은 `.obsidian-backup-…` 파일로 보존했다. 사용자가 일회성 접근을 승인한 뒤, **Chat의 실제 도구 상세 화면을 직접 펼쳐 `get_work_context(project_name="obsidian-agent-pilot")` 요청과 응답의 `status: ready`, `owner_agent: null`, 프로젝트 현황을 확인했다.** [확인 기록](../review/claude-desktop-supported-path.json)

이 연결은 저장된 Obsidian 맥락을 요청하여 읽는 경로다. Chat 입력·답변 원문 자동 수집이나 새 대화 자동 주입을 활성화하지 않는다. [공식 로컬 MCP 안내](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop)

개인 계정의 공식 원문 취득 경로로는 사용자가 요청하는 데이터 내보내기를 확인했다. 지속적인 자동 수신 방식은 아니다. 사용자 제공 manifest에서 로그인된 브라우저로 대화 ZIP을 받아 시험 A/B의 사용자 입력·AI 답변 4개가 알려진 원문과 정확히 일치함을 확인했다(한글·이모지·코드 공백·줄바꿈 포함). 시험 대화 2개는 총 8개 메시지로 식별했다. 전체 ZIP은 대화 44개, 약 1.82 MB이며 압축 해제 시 JSON 약 11.68 MB다. 전체 대화를 볼트로 가져오지는 않았다. [검증 결과](../review/claude-export-verified.json), [공식 내보내기 안내](https://support.claude.com/en/articles/9450526-export-your-claude-data)

앱 UI에서 내보내기 날짜를 2026-10-14부터 2026-10-14까지 지정했으나 확보된 대화 파일에는 7월 생성 대화도 들어 있다. 날짜 필터가 메시지·갱신 시점에 적용되는지, 실제 요청이 선택 범위를 반영했는지는 미확정이다. 파일 내 프로젝트 ID 필드는 없고 별도 프로젝트 ZIP은 다운로드 대기 시간 초과 후 ‘이미 사용한 링크’로 표시되어 확보하지 못했다. 따라서 프로젝트 소속 자동 분류는 미검증이다. 서비스가 주입한 `injected_prompt_block`은 사용자 발언으로 해석하지 않는다. 첨부 보존과 자동 수집도 미검증이다.

## Desktop 복사 경로 시험 (2026-10-14)

시험 대화의 사용자 입력 1개와 AI 답변 1개를 앱의 **메시지 전체 복사**로 복사하고, 빈 메모장 탭에 붙여 UTF-8 파일로 저장했다. 공식 export의 동일 메시지와 비교한 결과, 코드 펜스·이중 공백·빈 줄·한글·이모지가 보존됐으며 **CRLF를 LF로 맞추면 두 메시지가 일치**했다. 저장된 파일 자체는 export 텍스트와 바이트 단위로 같지 않다. 클립보드를 직접 읽은 것이 아니므로 어느 단계에서 줄바꿈이 바뀌었는지는 미확정이다. [검증 결과](../review/claude-desktop-copy-verified.json)

이 결과는 화면에서 선택한 메시지의 텍스트 복사 가능성을 보여준다. 자동 수집 기능을 활성화한 것은 아니다. UI에서는 대화·프로젝트 URL을 확인했지만 안정적인 메시지 UUID를 확보하지 못했고, 접근성 버튼 좌표가 갱신되지 않아 화면 좌표 조작이 필요한 경우가 있었다. 복사는 사용자 클립보드를 바꾸고 창을 활성화한다. 새 대화·이어쓰기 감지, 답변 완료, 수정·재생성, 긴 대화, 사용자 작업 간섭을 검증하기 전에는 무인 자동 백업으로 표시하지 않는다. 첨부와 자동 맥락 주입도 이 시험 범위에 포함되지 않는다.

재검증: `python review/verify-claude-copy.py C:/Users/minso/Downloads/conversations-000.zip`. 보존한 시험 파일 두 개를 비교하며 실제 볼트에는 쓰지 않는다.

## 복사 없는 상태 관측 시험과 판별기 (2026-10-15)

실제 시험 프로젝트에서 기존 대화에 가상 입력을 추가하고 별도 새 대화도 만들었다. 기존 대화는 4개에서 6개 메시지로 늘었으며, 생성 중 `문서 현재 스트리밍 중인 메시지`가 생성 후 번호가 붙은 메시지와 답변 작업 버튼으로 바뀌었다. 새 대화에는 다른 대화 UUID와 같은 프로젝트 UUID가 나타났다. 이 관측에 복사 버튼·클립보드·메모장은 사용하지 않았다. 시험 대화 작성과 화면 이동은 직접 조작했으므로 사용자 작업에 간섭하지 않는 무인 실행을 검증한 것은 아니다.

`obsidian_agent.desktop_ui`는 이미 확보한 접근성 트리를 읽는 **상태 판별기**다. 앱에 연결하거나 폴링하는 수집기가 아니다. 프로젝트 ID가 명시된 범위에 있고 주소·메시지 순서·개수·답변 작업 버튼이 일관적인 경우에만 `streaming_observed` 또는 `settled_observed`를 반환한다. 프로젝트 변경, 메시지 목록 누락, 지원하지 않는 구조는 전환 판단을 초기화한다. 메시지 UUID를 화면 순번에서 만들어내지 않으며, 화면 내용 해시도 원문 revision으로 취급하지 않는다.

```powershell
python -m obsidian_agent.desktop_ui --project-id 01a137d4-206e-70c5-8f61-0de68121ccc6 review/desktop-ui-probe/streaming.txt review/desktop-ui-probe/completed.txt review/desktop-ui-probe/new-chat.txt
```

위 명령은 보존된 가상 시험 관측값을 재생한다. 실제 볼트에 쓰거나 앱을 조작하지 않는다. 실제 3개 관측값에서 생성 중→종료와 대화 전환을 판별했고 전체 159개 테스트가 통과했다. [검증 결과](../review/claude-desktop-ui-verified.json)

**상시 자동 백업 연결은 보류 상태다.** 새 대화의 답변이 화면에 나타난 뒤에도 관측 도구가 이전 프로젝트 화면의 접근성 정보를 반환했다. 도구의 JavaScript 연결을 초기화한 뒤 최신 정보가 복구되어 관측 도구 캐시의 영향이 의심되지만, 정확한 원인은 확정하지 않았다. 같은 관측값이 반복된다는 사실만으로 최신임을 증명할 수 없다. 따라서 모든 판별 결과의 `freshness_verified`, `original_text_available`, `safe_to_auto_archive`는 false다. 백그라운드 연결·최신성 검증·정확한 원문 확보가 해결되기 전에는 이 판별기를 원문 저장소에 연결하지 않는다. 수정·재생성의 실제 시험 및 자동 맥락 주입도 남아 있다.

## 실험 수집기에서 구현한 것

공식 export에서 고른 대화만 가져오는 MCP·CLI 기능은 별도로 구현했다. [선택 가져오기 안내](claude-export.md)를 따른다. 이 기능은 아래 CDP 수집기에 의존하지 않으며 실시간 수집을 활성화하지 않는다.

- 기존 기록 프로젝트에 Claude 조직 UUID·프로젝트 UUID를 한 번 연결한다. 제목으로 프로젝트를 추측하지 않는다.
- 연결 중 수신한 대화 상세 JSON에서 프로젝트·대화 UUID를 확인하고 본문을 원래 형태로 보존한다. 디코딩된 응답 본문이며 압축된 HTTP 전송 바이트와 같다는 주장은 하지 않는다.
- 원문과 영수증, 일별 대화 노트를 기존 저장소에 생성한다. 같은 응답은 중복 저장하지 않고 수정된 메시지는 이전 기록 참조와 함께 보존한다.
- `status`에서 설정·실제 저장 수·마지막 수집기 상태·누락 가능성을 구분한다. 기존 MCP `get_recording_status`에도 `desktop_chat` 상태가 포함된다(서버 재시작 후).
- `context`로 저장된 출처 연결 맥락을 출력한다. Chat 입력창에 자동으로 넣지는 않는다.

## 실행

아래 명령의 UUID는 실제 선택한 프로젝트 값으로 바꾼다. 기존 프로젝트 등록은 평소 MCP/CLI를 사용한다. 가상 값이나 기존 다른 프로젝트 ID를 그대로 사용하지 않는다.

```powershell
python -m pip install -e '.[desktop]'
python -m obsidian_agent.desktop_chat --vault C:/path/to/vault --project-id LOCAL_PROJECT_UUID bind --organization-id CLAUDE_ORGANIZATION_UUID --claude-project-id CLAUDE_PROJECT_UUID
python -m obsidian_agent.desktop_chat --vault C:/path/to/vault --project-id LOCAL_PROJECT_UUID status
```

연결할 Claude 앱은 로컬 디버깅 포트를 제공해야 한다. Electron의 일반 실행 옵션은 `--remote-debugging-port=9222`다. **현재 Claude 배포판이 이 옵션을 받아들이는지는 실제 실행으로 검증해야 한다.** 이미 실행 중인 앱에 인자만 추가해도 적용된다고 가정하지 않는다. 이 코드가 앱을 종료하거나 재시작하지는 않는다. 로그인 프로필을 복사하거나 앱 파일을 패치하지 않는다.

디버깅 포트에는 앱 검사 권한이 있으므로 외부에 공개하지 않는다. 수집기는 `127.0.0.1`의 지정 포트만 허용하며 프록시·리디렉션·외부 WebSocket으로 연결하지 않는다. 사용할 때만 디버깅 실행을 유지한다.

```powershell
python -m obsidian_agent.desktop_chat --vault C:/path/to/vault --project-id LOCAL_PROJECT_UUID watch --port 9222
```

선택할 Claude page가 여러 개면 자동 선택하지 않는다. `--target-id`로 실제 조회된 CDP target을 지정한다. 현재 연결된 page 하나만 관찰하므로 별도 창에서 진행한 대화를 수집했다고 표시하지 않는다. 연결 전 이미 끝난 응답은 얻을 수 없다. 시험할 대화는 연결 후 다시 열어 앱이 상세 JSON을 요청하게 한다.

종료는 Ctrl+C. 기존 프로젝트 기록을 중지하거나 `unbind`하면 이후 수집은 차단된다. 보존한 원문은 삭제하지 않는다. 앱 종료·연결 끊김 시 수집기도 종료하며 상태는 `disconnected`다. 재연결·자동 실행 설정은 아직 없다. 프로세스가 비정상 종료돼도 15초 지난 heartbeat는 `stale`로 표시한다.

```powershell
python -m obsidian_agent.desktop_chat --vault C:/path/to/vault --project-id LOCAL_PROJECT_UUID context
python -m obsidian_agent.desktop_chat --vault C:/path/to/vault --project-id LOCAL_PROJECT_UUID unbind
```

직접 확보한 JSON 응답을 **명시적으로** 검사·가져올 수도 있다. 이 명령은 클라우드에 요청하지 않는다. 응답 URL은 출처 검증용이며 query는 영수증에 남기지 않는다.

```powershell
python -m obsidian_agent.desktop_chat --vault C:/path/to/vault --project-id LOCAL_PROJECT_UUID ingest --response-url 'https://claude.ai/api/organizations/ORG_UUID/chat_conversations/CHAT_UUID' --file C:/path/to/response.json
```

## 브라우저 보조 연결 시험

2026-10-15: 사용자가 Desktop 사용을 유지하면서 브라우저 보조 연결을 허용했다. 설치 전 시험 확장과 네이티브 호스트를 준비했다. [브라우저 보조 연결 안내](browser-companion.md)를 따른다. 실제 서비스 응답 호환성과 자동 수집은 아직 검증하지 않았다.

접근성 관측에는 `--expected-conversation-id`로 독립적으로 알고 있는 이동 대상 UUID를 넣을 수 있다. 다른 대화의 관측을 거부하며 동일 대화의 최신성이나 원문 확보를 보장하지 않는다. 후속 대조 시험에서 연결 초기화 없이도 다음 관측이 최신으로 바뀌었으므로 캐시를 원인으로 확정하지 않는다.

## 수집 계약과 한계

실험 어댑터는 최상위 `uuid`, `project_uuid`, `chat_messages`와 메시지 `uuid`, `sender`, `text` 또는 `content`를 검증한다. Claude의 공식 호환성 계약이 아니며 현재 테스트 fixture는 가상 데이터다. 실제 응답 형식이 다르면 내용을 임의 해석하지 않고 거부한다. 메시지의 모든 필드는 raw JSON에 남고 노트는 텍스트 보기다. JSON Pointer가 원문 위치를 가리킨다.

최종 답변 스트림(SSE)은 아직 처리하지 않는다. 새 답변 뒤 상세 JSON 요청이 없으면 그 답변은 저장되지 않는다. 완료된 HTTP 응답을 받았다는 이유로 AI 답변이 끝났다고 간주하지 않는다. 원문 수신에 `observed_snapshots_only`, `answer_finality_unknown`을 붙인다. 첨부 바이너리·닫힌 대화·과거 누락·별도 백업은 보존 완료 대상이 아니다. `live_verified`와 `automatic_context_restoration`은 아직 false다.

로그는 본문·쿠키·요청 헤더를 출력하지 않는다. 상태의 `snapshot_rejected_or_write_failed`는 프로젝트 불일치·미지원 스키마·기록 중지·저장 실패 등을 의미한다. `raw_saved_notes_need_rebuild`는 원문이 보존됐지만 노트 충돌 등을 해결해야 한다는 뜻이다.

## 검증 기준

자동 테스트는 임시 vault와 가상 응답을 사용한다. 실제 로컬 HTTP/WebSocket 시험 서버로 연결→응답 수신→원문 보존을 검사하지만 이는 Claude 실사용 성공을 뜻하지 않는다. 실제 앱에서 한글·이모지·빈 줄·코드·이중 공백의 원문 대조, 다른 프로젝트 제외, 새 대화/이어쓰기, 생성 종료, 수정/재생성, 재시작을 통과해야 자동 기록 기능으로 승격한다.

참고: [Electron 실행 옵션](https://www.electronjs.org/docs/latest/api/command-line-switches), [CDP Network](https://chromedevtools.github.io/devtools-protocol/tot/Network/).
