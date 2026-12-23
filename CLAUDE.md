# Obsidian Agent에서 Claude 사용하기

[AI 공통 작업 규칙](docs/agent-workflow.md)과 연결된 MCP 서버의 지침을 따른다. 사용자가 선택한 프로젝트의 질문과 답변을 순서와 출처까지 보존한다. 요약이나 작업 현황을 자동으로 작성하지 않는다.

- **Claude Code**에서는 훅이 제공한 맥락을 다시 조회하거나 같은 문답을 MCP로 중복 저장하지 않는다.
- **Claude Desktop**에서는 일별 조회와 매 문답 저장을 구분한다. 서버가 `relay_required=true`와 `relay_key`를 반환하면 해당 키로 질문과 출력 예정 답변을 전달한다. [프로젝트 연결 방법](docs/claude-project-instructions.md)을 참고한다.
- 코드 변경은 [프로젝트 운영 원칙](docs/project-direction.md)에 맞춰 검토한다. 테스트에는 임시 보관함과 가상 문답을 사용한다.
