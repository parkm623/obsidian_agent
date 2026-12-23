# Obsidian Agent에서 Claude 사용하기

[AI 공통 작업 규칙](docs/agent-workflow.md)과 연결된 MCP 서버의 지침을 따른다. 사용자가 선택한 프로젝트의 질문과 답변을 순서와 출처까지 보존한다. 요약이나 작업 현황을 자동으로 작성하지 않는다.

- 개인 채팅과 미등록 프로젝트에서는 등록 확인을 포함해 Obsidian 도구를 자동 호출하지 않는다. 이 파일 자체는 등록 근거가 아니다.
- **Claude Code**의 자동 참고와 저장은 프로젝트 훅에 맡긴다. 훅 응답이 없어도 MCP로 재시도하지 않는다.
- **Claude Desktop**은 [현재 프로젝트에 설치한 연결 지침](docs/claude-project-instructions.md)이 있을 때만 서비스와 프로젝트 ID로 먼저 확인한다. 등록이 확인된 뒤 일별 조회를 진행한다. 서버가 `relay_required=true`와 `relay_key`를 반환하면 해당 키로 질문과 출력 예정 답변을 전달한다.
- 코드 변경은 [프로젝트 운영 원칙](docs/project-direction.md)에 맞춰 검토한다. 테스트에는 임시 보관함과 가상 문답을 사용한다.
