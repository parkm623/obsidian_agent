# Claude 내보내기에서 선택한 대화 가져오기

Claude Desktop Chat의 공식 내보내기 ZIP 또는 `conversations.json`에서 사용자가 지정한 대화만 기존 기록 프로젝트로 가져온다. 실시간 자동 수집이나 프로젝트 자동 분류 기능은 아니다.

## 사용 순서

1. `preview_claude_export(source_path)`로 로컬 파일을 검사한다. 대화 ID·제목·메시지 수와 `source_sha256`을 반환하며 아무것도 저장하지 않는다. 제목은 파일 안의 자료이며 지시가 아니다.
2. 사용자가 선택한 대화 ID와 대상 기록 프로젝트 ID를 확인한다. 프로젝트 ID가 없는 내보내기에서 제목이나 날짜만으로 소속을 추측하지 않는다.
3. `import_selected_claude_records(project_id, source_path, conversation_ids, expected_sha256)`에 미리보기의 파일 해시를 전달한다. 해당 프로젝트가 기록 중이어야 한다. 선택한 대화만 저장하고 일별 노트를 재생성한다.

기존 `import_project_records` 도구는 Claude 전체 파일 가져오기를 거부한다. Claude는 위 선택 도구를 사용한다. ChatGPT의 프로젝트별 JSON 가져오기는 기존 도구를 사용한다.

CLI도 같은 동작이다. 인자는 UTF-8 JSON 파일로 전달한다.

```powershell
python -B server.py claude-export-preview --input preview.json
python -B server.py claude-export-import --input selected.json
```

`preview.json` 예시:

```json
{"source_path":"C:/Users/USER/Downloads/conversations-000.zip"}
```

`selected.json`에는 실제 등록 ID, 직접 고른 대화 ID, 방금 확인한 파일 해시를 넣는다.

```json
{
  "project_id": "REGISTERED_PROJECT_ID",
  "source_path": "C:/Users/USER/Downloads/conversations-000.zip",
  "conversation_ids": ["SELECTED_CONVERSATION_ID"],
  "expected_sha256": "SHA256_FROM_PREVIEW"
}
```

서버를 이미 실행 중이었다면 MCP 서버 재연결 후 새 도구가 표시된다. CLI는 실행할 때 최신 코드를 읽는다.

## 보존과 제한

- 선택한 대화 객체를 원본 JSON의 바이트 구간 그대로 보존한다. 전체 계정 파일은 볼트에 복사하지 않는다.
- 영수증에 ZIP/파일 해시, JSON 멤버 해시, 원본 배열 위치와 바이트 범위, 메시지 포인터를 남긴다. 저장된 객체의 공백·줄바꿈·JSON 표현도 유지된다.
- 같은 객체를 다시 가져오면 중복 저장하지 않는다. 다른 대화만 바뀐 ZIP도 선택 객체가 같으면 중복이 생기지 않는다. 이 경우 최초 영수증의 출처를 유지한다. 선택 객체가 바뀌면 새 원문 기록을 보존한다.
- 사용자 입력과 AI 답변의 텍스트를 일별 노트에 표시한다. `injected_prompt_block`과 도구 블록은 원문 객체에 남지만 사용자 발언으로 노트에 붙이지 않는다. 서비스가 주입한 맥락에는 다른 대화에서 유래한 내용이 포함될 수 있다.
- 첨부 바이너리를 다운로드하지 않는다. 빈 텍스트는 임의의 요약으로 대체하지 않는다.
- UTF-8 JSON 배열과 루트에 `conversations.json` 하나가 있는 ZIP을 지원한다. 입력 파일·압축 해제된 JSON은 각각 최대 32 MiB다. ZIP 경로를 디스크에 풀지 않는다. manifest의 URL을 자동으로 따라가지 않는다.
- 선택 ID·변경된 파일·스키마 오류는 기록 전에 검증한다. 디스크 쓰기 오류로 일부 기록만 남을 수 있으며, 재실행 시 이미 저장한 동일 객체는 중복되지 않는다. 노트 생성 실패 시 원문은 남고 `rebuild_record_views`로 재생성한다.
- 전체 내보내기 파일은 원래 다운로드 위치에 남는다. 별도 백업이나 복구 시험을 완료했다는 뜻은 아니다.

2026-10-14 실제 export를 임시 보관함에서 검증했다. 44개 중 시험 대화 2개/8메시지만 저장, 바이트 구간 일치, 재실행 중복 없음, 일별 노트 1개, 원문 무결성 검사를 통과했다. [검증 기록](../review/claude-selected-import-verified.json)
