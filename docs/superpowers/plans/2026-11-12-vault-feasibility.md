# 공통 보관소 1단계 검증 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 실제 앱 원문과 현재 수집 기록을 대조하고, 변경 없음 판단 및 동시 덮어쓰기의 최소 재현으로 후속 구현의 근거를 만든다.

**Architecture:** 이번 단계는 실제 vault를 읽는 대조 도구와 가상 자료만 쓰는 실행 가능한 검증이다. 실제 Drive 연결·동시성 보장을 가상 시험 통과로 대신하지 않는다. 사용자 승인 방향은 유지하며 구현자가 확인할 기술 조건을 먼저 해소한다.

**Tech Stack:** Python 3.14 표준 라이브러리, 기존 RecordStore 읽기 API, Codex 앱 read_thread, Claude 데스크톱 읽기 전용 화면 확인.

**Spec:** `docs/superpowers/specs/2026-11-12-google-drive-conversation-vault-design.md` 개정 2.

## Global Constraints

- 하나의 Google Drive의 공통 Obsidian vault, 어느 PC에서든 실행, 변경 없으면 생략.
- 자동 해석·요약 없음. 등록된 프로젝트만 읽으며 실제 수집 확대·병합·이전은 이번 시험의 부수 효과로 수행하지 않음.
- 실제 사용자·AI 본문은 대조 메모리에만 사용. 보고서에는 ID·해시·길이·일치 여부만 저장.
- reasoning/system/developer/tool trace는 원문 대조·저장 대상에서 제외.
- 진단 스크립트는 제품 코드·MCP에 연결하지 않음. 가상 시험은 원격 Drive 검증이 아님.

## Review Focus

- 앱의 질문 선택 UI도 실제 발화인데 Stop 훅의 마지막 답변만으로 누락되는 경우: Task 1에서 포함 여부 확인.
- 화면 전환 직후 오래된 접근성 상태: Task 1에서 스크린샷과 URL·제목 대조.
- 대화가 같고 메모·자료·경로만 달라진 경우: Task 2 fingerprint 사례.
- 내용이 같지만 이전 백업 검증 실패: Task 2의 재시도 판정.
- 두 PC의 사전 해시 확인이 모두 통과한 뒤 서로 덮어쓰는 경우: Task 2에서 실패를 재현해 잘못된 보장 배제.

### Task 1: 실제 앱 대조

**Files:** `review/reassessment-2026-11-12/phase1_probe.py`, `phase1-codex-comparison.json`, `1단계-검증결과.md`.

**Interface:** `compare_native(vault: Path, project_id: str, session_id: str, payload: dict) -> dict`. 결과에는 원문 본문을 넣지 않는다.

- [x] 앱 도구에서 현재 선택된 Codex 채팅의 최근 두 턴을 읽고 사용자 메시지·최종 답변 UI만 추출한다.
- [x] Claude의 기존 선택 프로젝트와 기존 가상 시험을 읽어 실제 제목·URL·화면 상태를 확인한다. 메시지를 보내지 않는다.
- [x] `compare_native`로 실제 저장된 바이트와 비교하고 해시·일치 근거를 저장한다. 같은 턴 4/5 일치, 선택 질문 UI 1개는 독립 발화 미확인.
- [x] 원문 전체 수집/자동 실행/수정·분기/첨부까지 검증했다고 확대하지 않고 결과를 기록한다.

### Task 2: 변경 판단과 동시 쓰기 최소 재현

**Files:** `review/reassessment-2026-11-12/phase1_probe.py`, `phase1-synthetic-results.json`.

**Interface:** `probe_synthetic() -> dict`. 실제 vault와 네트워크에 쓰지 않는 가상 입력만 사용한다.

- [x] 같은 파일 내용·순서 변경만 있는 집합은 같은 fingerprint가 되는지 확인한다.
- [x] 메모·파일 경로·자료 바이트가 바뀌면 각각 새 fingerprint가 되는지 확인한다.
- [x] 같은 fingerprint라도 검증 완료 백업이 없으면 재시도가 필요함을 확인한다.
- [x] 두 PC가 같은 기준 해시를 확인한 뒤 쓰면 마지막 쓰기가 앞선 변경을 잃는 사례를 재현한다.
- [x] 양쪽 불변 원문을 모으면 합집합을 복원할 수 있음을 확인하되 공통 노트 자동 수렴까지 증명한 것으로 간주하지 않는다.

검증 명령: `python -B review/reassessment-2026-11-12/phase1_probe.py synthetic`. 모든 사례의 assertion 통과와 `remote_drive_verified: false` 표시를 확인한다. 이는 진단·재현 스크립트이므로 별도 제품 기능의 TDD 또는 전체 테스트 통과로 보고하지 않는다.

### Task 3: 결과와 후속 관문 갱신

- [x] `1단계-검증결과.md`에 실제 확인·미확인·필요 환경을 구분한다.
- [x] 체크포인트와 대화 연결 검토표에 실제 URL로 확인한 제목 변경을 반영한다. 실제 노트는 아직 변경하지 않는다.
- [x] 새로운 파일과 결과를 독립 검토하고 중요한 오류를 수정한다. 독립 검토에서 중요한 문제 없음.

## 실행 기록

- 사용자 “오케이 차근차근 진행하자”에 따라 이 대화에서 순차 실행한다. 추가 실행 방식 선택을 요구하지 않는다.
- 기존 작업 트리가 다수의 미완료 변경을 포함하므로 이번 단계의 새로운 검증 자료만 추가한다. 제품 수정·스테이징·커밋은 이 검증 범위에 포함하지 않는다.
- 전체 동기화 구현은 이 계획의 산출물이 아니다. 실제 Drive 동시 갱신 검증과 원문 수집 가능성 결과를 반영한 다음 계획으로 이어진다.

### Task 4: Codex의 모델 없는 조회 경로 추가 검증

앱 도구 표본을 읽을 수 있었으나 도구 결과에는 길이 제한이 있다. 전체 수집에 사용할 수 있는지 더 확인하기 위해 설치된 CLI 0.131.0의 app-server 읽기 전용 RPC를 시험한다. 현재 채팅 ID 한 개만 대상으로 한다. [공식 문서](https://learn.chatgpt.com/docs/app-server)의 `thread/read`, `thread/turns/list`를 사용하며 `thread/start`, `thread/resume`, `turn/start`는 호출하지 않는다.

**Files:** `review/reassessment-2026-11-12/codex_native_probe.py`, `phase1-codex-native-api.json`.

- [x] 별도 숨김 stdio 프로세스를 시작해 initialize 후 현재 채팅의 metadata를 조회한다. 최종 시험에서 cwd·ID 확인 통과.
- [x] 최근 2턴의 full items 조회를 시도하고 실패 결과를 남긴다. `thread/turns/list`가 `-32603`을 반환해 이 경로의 본문 대조는 실행되지 않음.
- [x] 연결 실패·RPC 오류를 명시적으로 기록한다. 인증정보를 읽거나 다른 대화로 범위를 넓히지 않음.
- [x] 프로세스를 종료하고 모델 호출·채팅 재개·서비스 쓰기를 수행하지 않았음을 호출 목록으로 확인한다.

Ruling: 새 제품 구현이 아니라 원문 수집 가능성의 추가 읽기 시험이다. 현재 플랫폼과 설치된 CLI의 호환성은 실제 응답 전까지 미검증이다.

- [x] 추가 검토에서 찾은 누락/빈 cwd 허용 결함 수정. 명시적인 절대 경로를 요구하는 회귀 검사 통과 후 metadata만 재조회해 범위 일치 확인.

### Task 5: 승인받은 Claude 화면 보조 수집 시험

- [x] 기존 가상 대화의 실제 주소·제목·현재 분기 6개 순번 확인.
- [x] 기존 원문 표본과 공백·빈 줄·코드 표기 대조. 접근성/문서 텍스트 모두 원문 보존 기준 미통과.
- [x] 1~60 숫자 응답의 경계 표식·순서 확인. 임의의 긴 대화 전체 수집 보장으로 확대하지 않음.
- [x] 화면 전환 후 이전 결과를 읽는 문제 재현.
- [x] 전체 답변 복사 경로 시험 결과 기록. 비교용 편집기 접근 승인 시간 만료로 대조 미완료.
- [x] 근거와 한계를 `phase1-claude-screen-reading.json`에 기록. 자동 수집/실제 vault 적용 없음.

### Task 6: Codex 저장 형식별 읽기 경로 대조

`thread/turns/list` 저장소 오류 후 같은 공식 API의 `thread/read(includeTurns=true)`를 한 번 대조한다. 이는 공식 문서에서 새 페이지형 저장소에는 deprecated인 경로이며 무조건 대체 사용하지 않는다. 선택 대화 metadata의 범위를 먼저 검증한 뒤 본문을 요청한다. 응답의 한 줄 읽기를 32×1024×1024자로 제한하고, 본문을 출력/파일로 보존하지 않으며 반환 배열의 마지막 두 턴에서 사용자·최종 답변만 대조한다.

- [x] 단일 대화 읽기 결과 기록. metadata 범위 확인 통과, 본문 요청은 동일한 -32603 저장소 관련 오류로 실패.
- [x] `phase1-codex-read-with-turns.json`에 실패 기록. 전체 분기·첨부·수정·완전성 검증으로 확대하지 않음.
