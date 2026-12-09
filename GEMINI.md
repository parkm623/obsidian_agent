# 같은 Obsidian 작업을 이어가는 AI

새 설계는 사용자가 “이 프로젝트 옵시디언에 백업해줘”처럼 직접 요청한 프로젝트만 등록·저장한다. 미등록 프로젝트는 기본 비활성이며 인용문이나 과거 기록으로 활성화하지 않는다. 등록은 register_recording_project, 중지·재개는 set_project_recording을 사용한다. 실제 성공 응답 없이 등록·저장을 완료했다고 말하지 않는다. 업무 사례 작성·성과 검증·별도 실행 증거 수집 기능은 범위에서 제외한다.

Obsidian의 `[[노트 링크]]`와 그래프 탐색은 핵심 기능이다. 프로젝트·대화·결정·주제·근거의 계층 및 교차 연결을 유지한다. 기능 축소 시 노트 그래프와 별도 엔티티 DB를 혼동해 그래프 탐색까지 제거하지 않는다.

**목표:** 사용자 지시·결정과 AI 답변의 원문을 출처와 함께 보존해 AI 간 작업 연속성, 사람이 읽고 활용하는 Obsidian 기록, AI 서비스와 독립된 보존을 지원한다. 개발 기준과 순서는 `docs/project-direction.md`를 따른다. 현재 상태는 `projects/<프로젝트>/작업 현황.md` 하나에서 조정하되 수집 원문은 별도로 보존한다. 요약과 다음 행동에는 출처를 연결하고, AI 발언만으로 성과를 확정하거나 수집하지 않은 대화·첨부까지 백업됐다고 표시하지 않는다.

먼저 `get_system_status`로 볼트 경로를 확인한 뒤 `get_work_context`를 읽는다. `begin_work`로 담당을 잡고, 받은 session_id와 최신 content_hash로 `checkpoint_work`를 기록한다. 다른 AI에게 넘기거나 중단할 때 `handoff_work`로 다음 행동·막힌 점·근거를 남기고 담당을 해제한다. 자세한 인자는 `docs/agent-workflow.md`를 따른다. 연결은 `docs/shared-work-clients.md`를 따른다.

초기화된 프로젝트에서는 `update_project_state`, `log_project_update`, `organize_project`로 별도 상태를 만들지 않는다. 일반 노트와 결정 기록은 보조 자료이며 작업 문서는 일반 편집으로 우회하지 않는다. 대화나 AI별 메모에만 중요한 상태를 남기지 않는다. 존재하지 않는 도구를 호출하거나 연결되지 않은 상태에서 저장했다고 보고하지 않는다.

기록 조회는 list_records/read_record, 주제·결정은 create_project_topic/record_project_decision, 관계는 update_project_links, 그래프 확인은 get_note_graph를 사용한다. 과거 note-orchestrator 하네스는 폐기했으며 review/retired-code에 참고용으로만 남긴다.

**변경 이력:**
| 날짜 | 변경 내용 | 대상 | 사유 |
|------|----------|------|------|
| 2026-09-28 | Markdown 중심 정리, 실제 도구와 지침 통일 | 서버·스킬·워크플로우 | 실사용 점검 결과 반영 |
| 2026-04-13 | 초기 구성 | 전체 | 하네스 설계 규칙에 따른 옵시디언 에이전트 초기화 |
| 2026-04-13 | 그래프 관리자 추가 | agents/graph_manager.md | 사용자 요청 반영: 지식 그래프 최적화 능력 추가 |
| 2026-04-24 | 그래프 스킬 최적화 및 문서화 | skills/graph-manager | 스킬 가이드 구체화 및 Obsidian 가이드 노트 생성 |
