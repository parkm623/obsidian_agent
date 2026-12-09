# 여러 AI에서 같은 작업 이어가기

Claude Desktop, Claude Code, Codex, Gemini CLI가 **같은 로컬 서버 코드와 같은 설정 파일**을 사용하면 `projects/<프로젝트>/작업 현황.md`를 함께 읽고 갱신할 수 있습니다. 선택 프로젝트는 수집 원문과 작업 현황을 함께 조회합니다. 자동 수집·맥락 주입은 프로젝트 훅을 설치한 Codex/Claude Code가 대상이며, 다른 MCP 클라이언트는 기록 도구를 명시적으로 호출합니다. 실제 작업 순서는 [에이전트 작업 규칙](agent-workflow.md)을 따릅니다.

## 연결 설정 만들기

저장소의 `server.py`, 필요한 패키지가 설치된 Python 실행 파일, 사용할 `obsidian_agent.toml` 파일의 절대 경로를 준비합니다. 이 TOML의 `vault_path`는 모든 클라이언트가 사용할 원본 Obsidian 보관함을 가리켜야 합니다. 클라이언트별 보관함 복사본이나 별도의 서버 복사본을 만들지 않습니다. 기존 `OBSIDIAN_VAULT_PATH` 환경변수는 이 값을 우선해서 덮어쓸 수 있으므로 각 클라이언트의 실제 보관함 경로도 확인하세요.

저장소 루트에서 다음 Python 코드를 실행하면 클라이언트별 설정 조각을 출력할 수 있습니다. 경로는 실제 환경에 맞춰 바꾸세요.

```python
from obsidian_agent.client_setup import generate_client_configs

snippets = generate_client_configs(
    python_path=r"C:\Python\python.exe",
    server_path=r"C:\Projects\obsidian_agent\server.py",
    config_path=r"C:\Projects\obsidian_agent\obsidian_agent.toml",
)
print(snippets["codex"])
print(snippets["claude_desktop"])
```

이 함수는 문자열만 반환합니다. 기존 설정을 읽거나 덮어쓰지 않고, 프로그램 설치나 실제 MCP 연결도 수행하지 않습니다. 공백과 Windows 역슬래시는 JSON/TOML 형식에 맞게 처리됩니다. 실행 파일 경로를 따옴표로 한 번 더 감싸거나 `args`를 셸 명령 한 줄로 합치지 마세요.

| 클라이언트 | 반환 키 | 설정 위치와 병합 대상 |
| --- | --- | --- |
| Codex | `codex` | `~/.codex/config.toml`의 `[mcp_servers.obsidian_agent]` 및 `.env` |
| Claude Desktop | `claude_desktop` | Windows `%APPDATA%\Claude\claude_desktop_config.json` 또는 macOS `~/Library/Application Support/Claude/claude_desktop_config.json`의 `mcpServers` |
| Claude Code | `claude_code` | 프로젝트 루트 `.mcp.json`의 `mcpServers` |
| Gemini CLI | `gemini_cli` | `~/.gemini/settings.json` 또는 프로젝트 `.gemini/settings.json`의 `mcpServers` |
| 기타 로컬 stdio MCP 클라이언트 | `generic` | 해당 클라이언트 문서에 따라 `command`, `args`, `env`를 적용 |

기존 설정에서 **`obsidian_agent` 항목만** 병합하세요. 다른 서버·모델·권한·인증 설정은 유지합니다. 같은 서버가 `obsidian-agent`처럼 다른 이름으로 이미 등록되어 있다면 중복 추가하지 말고 기존 항목의 경로를 확인해 갱신합니다. 모든 조각에는 동일한 절대 경로의 `OBSIDIAN_AGENT_CONFIG`가 들어갑니다. 설정 파일에는 비밀값을 복사할 필요가 없습니다. 개인 절대 경로가 포함된 프로젝트 설정을 다른 사람에게 배포할 때에는 각자의 경로로 조정해야 합니다.

2026-09-28 공식 문서 확인: [Codex MCP 설정](https://learn.chatgpt.com/docs/extend/mcp?surface=cli), [Claude Code MCP와 프로젝트 범위](https://code.claude.com/docs/en/mcp), [MCP 공식 Claude Desktop 로컬 서버 안내](https://modelcontextprotocol.io/docs/develop/connect-local-servers), [Gemini CLI MCP 설정](https://geminicli.com/docs/tools/mcp-server/), [Gemini CLI 설정 위치](https://geminicli.com/docs/reference/configuration/).

## 실제 연결 확인

1. 설정 적용 또는 서버 업데이트 후 해당 클라이언트의 MCP 서버를 재시작·재연결합니다. 필요하면 앱을 완전히 종료한 뒤 다시 실행합니다. 프로젝트 서버 승인 요청이 나오면 내용을 확인합니다.
2. 클라이언트에서 `get_work_context(project_name="프로젝트명")`를 실제 호출합니다. 설정 항목이 존재한다는 사실만으로 연결 성공이라고 판단하지 않습니다.
3. 다른 클라이언트에서 같은 호출을 하여 `path`, `work_id`, 최신 `content_hash`가 같은지 확인합니다. 아직 초기화하지 않은 프로젝트는 `initialized: false`가 반환되므로 먼저 명시적인 자료로 초기화합니다.
4. 한 클라이언트가 작업을 인계한 뒤 다른 클라이언트가 다시 읽어 최신 상태를 이어받는지 확인합니다. 저장된 과거 테스트 수는 현재 연결이나 코드 검증 결과가 아닙니다.

이 설정은 서버를 실행할 수 있고 같은 로컬 파일시스템에 접근하는 **MCP 호환 클라이언트**용입니다. 모델 자체에 모든 외부 서비스 접근 권한이 생기는 것은 아닙니다. 일반 웹 채팅·클라우드 앱이 내 PC의 stdio 서버에 자동 연결되지는 않습니다. 그런 환경에는 해당 제품이 지원하는 접근 가능한 연결 방식이 별도로 필요하며, 이 프로젝트는 공개 HTTP 서버나 인증 브리지를 제공하지 않습니다. 다중 기기 클라우드 동기화나 네트워크 드라이브 간 잠금도 보장하지 않습니다.
