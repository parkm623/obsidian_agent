# 여러 AI 앱에 같은 보관함 연결하기

같은 PC의 Codex, Claude Desktop, Claude Code, Gemini CLI가 동일한 보관함을 사용하도록 설정합니다. PC가 여러 대라면 [Drive 동기화](drive-sync.md)를 참고하세요.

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

## 실제 연결 확인

1. 설정을 적용하고 각 앱에서 `obsidian_agent`를 다시 연결합니다. 도구 승인이 필요하면 대상과 권한을 확인하세요.
2. 각 앱에서 `get_system_status`를 호출해 같은 보관함을 가리키는지 확인합니다.
3. [프로젝트 식별](mcp-chat.md#프로젝트-자동-식별) 결과가 일치하는지 확인합니다. 폴더를 쓰는 앱은 등록한 작업 폴더를, Claude Desktop은 해당 Claude 프로젝트를 사용합니다.
4. 보존해도 되는 짧은 질문을 보내고 [수신 상태](daily-chat.md#저장-상태와-원문-대조)를 확인합니다. 다른 앱에서 같은 프로젝트의 새 채팅을 열고 앞선 문답이 참고되는지 확인합니다.

이 설정은 로컬 MCP 서버를 실행할 수 있는 앱에서 사용합니다. 다른 앱이나 웹 채팅에는 별도 연결이 필요합니다.
