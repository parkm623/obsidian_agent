# Google Drive 백업

[여러 PC 간 동기화](drive-sync.md)는 전용 비공개 폴더를 사용한다. 동기화 파일은 이 백업의 업로드·복구 검증 이력에 포함하지 않는다.

[새 PC 자동 복원](new-pc-restore.md)은 이 폴더에 저장한 프로젝트 ZIP과 그룹·번호 JSON을 사용한다. 새 PC의 Google 인증은 읽기 전용이고 기존 예약 업로드와 독립적이다.

명시적으로 등록하고 Drive 백업 대상으로 설정된 프로젝트를 ChatGPT/Codex에 연결된 Google Drive 플러그인으로 각각 ZIP으로 올린다.
데스크톱용 Drive 로그인이나 동기화 폴더는 사용하지 않는다.

- 대상 볼트: `C:/Users/minso/Desktop/Min/Dev/github/ai-vault`
- 프로젝트 대상은 실행 시 `review/drive_backup_targets.py <vault> --automation-id obsidian-drive`로 조회한다. 목록이 비면 프로젝트 ZIP만 건너뛴다. 그룹 설정은 별도로 확인한다.
- 기존 승인 프로젝트: `obsidian-agent-pilot` (`f0a7cb5e-67e5-4667-8f97-d8e279e120c4`). 새로운 프로젝트는 사용자가 명시적으로 등록할 때 함께 편입된다.
- Drive 폴더: https://drive.google.com/drive/folders/1J65SqxpVlAUbEDQLBm_fXK6IM-xiD8dS
- 로컬 작업 위치: `review/backup-rehearsal-data/` (Git 제외)
- Python: `C:/Users/minso/AppData/Local/Python/pythoncore-3.14-64/python.exe`

## 프로젝트 ZIP 실행 절차

아래 절차를 대상 목록의 **각 프로젝트별로** 수행한다. 읽기만으로 미등록 프로젝트를 등록하거나 과거의 다른 프로젝트를 일괄 편입하지 않는다. 한 프로젝트의 실패로 다른 프로젝트를 완료로 표시하지 않는다.

1. 대상 목록을 현재 설정에서 읽는다. 각 항목의 `project_id`, `folder_id`, `automation_id`, `archive_prefix`를 그대로 사용한다. 프로젝트 기록 중지, 정책 중지, 등록된 대상 폴더/예약과 현재 정책 불일치 시 목록에서 제외된다. 정책 파일 오류는 실패로 보고하고 이름이나 폴더를 추측하지 않는다.
2. `review/backup-rehearsal-data/<project_id>/<한국날짜-실행시각>/` 형태의 새 작업 폴더를 정한다. 기존 폴더는 덮어쓰지 않는다. 서로 다른 프로젝트의 ZIP·receipt·복구 폴더를 공유하지 않는다.
3. `review/prepare_backup_rehearsal.py <vault> <project_id> <새 작업 폴더>`를 실행한다.
   설치한 패키지에서는 `python -m obsidian_agent.portable_backup <vault> <project_id> <새 작업 폴더>`로 같은 결과를 만든다.
   `report.json`의 `local_restore_verified`가 true인지 확인한다. 원본이 복사 중 바뀌었으면 새 폴더로 한 번 재시도하고 계속 실패하면 보고한다.
   `group_settings_invalid`가 true이면 개별 ZIP 백업을 계속하되 통합 복원은 미검증 상태로 보고한다. 그룹·번호 설정을 점검하고 새 ZIP과 JSON을 함께 준비한다. `group_settings_sha256`은 그 시점의 통합 JSON을 찾기 위한 값이다. JSON 자체는 아래의 별도 단계에서 검증한다.
4. 같은 `project_id`와 `folder_id`에 해당하는 그날의 검증 백업만 중복 대상으로 판단한다. `.obsidian_agent/backup-status/<project_id>/`의 스냅샷 또는 로컬 `drive-receipt.json`과 Drive 파일 목록/ID를 대조한다. 다른 프로젝트의 같은 날짜 백업으로 건너뛰지 않는다. 기존 pilot 이름의 과거 ZIP도 receipt의 프로젝트 ID로 확인한다. 이전 실패/결과 불명 호출은 파일 목록과 기록부터 확인한다.
5. 업로드 직전에 대상 목록을 다시 읽어 해당 `project_id`의 설정이 여전히 같은지 확인한다. 중지·대상 변경이면 업로드하지 않는다. Drive `upload_file`로 `selected-project.zip`을 `<archive_prefix>-YYYY-MM-DD-HHmm.zip` 이름으로 해당 `folder_id`에 올린다. ZIP 형식 그대로 보존한다.
6. `get_file_metadata`로 파일 ID·폴더·크기를 확인하고, `fetch(download_raw_file=true, include_base64=false)`로 원격 파일을 내려받는다. 다운로드 URL은 기록이나 사용자 메시지에 노출하지 않는다.
7. `review/verify_drive_backup.py <내려받은 ZIP> <report.json의 archive_sha256> <새 복구 폴더>`를 실행한다. SHA256, 기록 무결성, 메시지 출처 링크, 맥락과 인덱스 재생성이 모두 성공해야 원격 복구 검증 성공이다.
8. 작업 폴더의 `drive-receipt.json`에 Drive 파일 ID/URL, 폴더 ID, SHA256, 백업 시각, 수집 건수, 업로드 확인과 원격 복구 확인 결과를 각각 저장한다. 재시도할 때 이 기록을 먼저 확인한다.
9. 내려받은 ZIP은 작업 폴더의 `downloaded-from-drive.zip`으로 보관하고, `verification_report`는 그 폴더 기준 복구 검증 JSON의 상대 경로로 기록한다. `review/publish_backup_status.py <vault> <project_id> --backup-receipt <drive-receipt.json 경로>`로 검증 근거를 상태 조회에 반영한다. 이 명령은 ZIP 해시·수집 원문 무결성과 복구 결과를 다시 확인한다.
10. 실제 heartbeat 실행이면 `run-receipt.json`에 `project_id`, `automation_id`, `execution_mode: "actual heartbeat invocation"`, `trigger_received_at`(시간대 포함), `scheduler_trigger_verified: true`, `result`를 저장한다. 새 업로드와 원격 복구를 모두 완료한 경우만 `result: "backup_verified"`, `new_upload_performed: true`, `new_remote_restore_performed: true`, `archive_sha256`을 기록한다. 그날 검증본이 있어 건너뛰면 `result: "skipped_already_verified_today"`, 두 수행 필드는 false로 둔다. `review/publish_backup_status.py <vault> <project_id> --scheduler-receipt <run-receipt.json 경로>`로 반영한다. 수동 시험을 예약 실행으로 기록하지 않는다. 중복 건너뛰기도 이 단계는 수행한다.

기존 백업은 자동 삭제하지 않는다. 볼트 원본이나 작업 현황을 백업 작업의 부수 효과로 편집하지 않는다. 로그인/권한 오류가 나면 성공으로 기록하지 말고 사용자에게 알린다. Drive 인증정보를 로컬 파일에서 추출하지 않는다.

상태 근거는 볼트의 `.obsidian_agent/backup-status/<project_id>/`에 별도로 저장한다. 이 상태 파일은 원문을 바꾸지 않으며 백업 ZIP 자체에는 포함되지 않는다. `separate_backup_verified`와 `restore_test_verified`는 검증된 스냅샷이 있다는 뜻이다. 이후 수집분은 `records_not_in_snapshot`으로 구분하며, 이후 변경된 노트나 미수집 첨부까지 백업됐다는 뜻이 아니다. 예약 기동 확인과 예약 실행에서 새 ZIP 업로드·복구 완료도 별도로 표시한다.

## 그룹 설정 자동 백업

그룹 백업을 추가한 `obsidian-drive` 예약에서 실행마다 한 번 확인한다. 프로젝트 ZIP이 없거나 이미 검증됐거나 일부 프로젝트 처리가 실패해도 이 절차는 독립적으로 진행한다. 그룹 백업의 성공과 실패도 프로젝트별 상태와 분리해 보고한다.

저장한 그룹 이름, 프로젝트와 채팅의 고유 ID, 선택 범위, 기본 그룹을 하나의 JSON으로 올린다. 채팅 본문과 제목 목록, 체크박스 관리 노트, 개인 메모, 등록·Drive 정책 파일은 포함하지 않는다. 마지막 그룹을 삭제해 빈 설정이 저장되었다면 그 상태도 백업한다.

- **기존 예약**은 아래 명령을 그대로 사용한다. 번호 목록을 제외하도록 지정된 예약에서는 그룹 설정만 담은 v1을 유지한다. 그룹을 한 번도 저장하지 않았다면 건너뛴다.
- **고정 번호 통합 백업**은 사용자가 번호표의 Drive 백업을 지정한 경우에만 사용한다. 아래 네 명령의 `--folder-id <folder>` 바로 다음에 `--include-numbers`를 넣는다. 예를 들어 `python -m obsidian_agent.group_drive <vault> --automation-id obsidian-drive --folder-id <folder> --include-numbers prepare <work>`로 시작한다. `check`, `verify`, `status`에도 같은 옵션을 쓴다.
- 통합 모드는 그룹 밖의 항목과 예약된 번호를 포함한 전체 ID·번호 대응표를 v2 JSON 안에 담는다. 번호표 파일 자체를 별도로 올리지 않는다. 그룹 파일 없이 번호표만 있으면 번호만 백업한다. 번호표가 없으면 그룹 설정만 백업하고, 두 파일 모두 없으면 건너뛴다. 손상된 번호표를 무시하고 통합 백업 성공으로 보고하지 않는다.
- 결과의 `groups_included`, `numbers_included`, `project_number_count`, `chat_number_count`로 실제 저장 범위를 확인한다. 그룹과 번호가 모두 있는 경우 수동 통합 내보내기와 같은 내용이다. 번호만 바뀌어도 파일명과 검증 기록이 달라진다.

저장소 루트에서 위 Python으로 실행한다. `<vault>`는 승인된 볼트 절대 경로, `<folder>`는 위에서 승인한 Drive 폴더 ID, `<work>`는 `review/backup-rehearsal-data/group-settings/<실행시각>/`의 새 절대 경로다. 폴더를 미리 만들지 않는다.

1. `python -m obsidian_agent.group_drive <vault> --automation-id obsidian-drive --folder-id <folder> prepare <work>`를 실행한다. `action=skipped`이면 이유를 기록하고 그룹 작업만 종료한다. 활성 정책이 없거나 예약·폴더가 다르면 업로드하지 않는다. `action=lookup`이면 다음으로 진행한다.
2. `previous_file_id`가 있으면 해당 Drive 파일을 확인한다. 승인 폴더 안에서 `name`이 정확히 같은 파일도 찾는다. 파일명은 `obsidian-group-settings-<SHA256>.json`으로 같은 설정에는 같은 이름을 쓴다. 기존 파일이 있으면 다시 올리지 않고 4단계에서 검증한다. 이전 업로드 결과가 불명확하면 먼저 원격 목록을 대조한다. 조회 오류, 권한 문제, 파일 충돌이 있으면 중복 업로드를 피하고 실패로 보고한다.
3. 원격 파일이 없을 때만 업로드 직전에 `python -m obsidian_agent.group_drive <vault> --automation-id obsidian-drive --folder-id <folder> check <work>`로 정책·설정·파일을 재확인한다. 이전 검증본이 실제로 사라진 것이 확인된 경우에만 `--missing-file-id <previous_file_id>`를 덧붙인다. `action=upload`가 나오면 연결된 Drive의 `upload_file`로 응답의 `path` 파일 하나를 `folder_id`에 `name` 그대로 올린다. 변환하지 않고 `application/json`을 사용한다.
4. `get_file_metadata`로 실제 파일 ID, 부모 폴더, 이름, 바이트 수를 확인한다. Drive가 SHA256을 제공하면 함께 대조한다. `fetch(download_raw_file=true, include_base64=false)`로 원격 원본을 `<work>/downloaded-from-drive.json`에 받는다. 내려받은 원본과 실제 메타데이터를 사용해 아래 명령을 실행한다. 다운로드 URL을 로그에 남기지 않는다.

```text
python -m obsidian_agent.group_drive <vault> --automation-id obsidian-drive --folder-id <folder> verify <work> <work>/downloaded-from-drive.json --file-id <id> --parent-id <parent> --name <name> --size <bytes>
```

`action=verified`일 때만 다운로드 해시와 복원 미리보기 성공을 보고한다. 기존 파일 재검증과 새 업로드를 구분한다. 오류가 나면 작업을 성공으로 기록하지 않는다. 설정이 바뀌었다면 새 작업 폴더에서 다시 준비한다. 자동화는 운영 설정을 복원하거나 이전 사본을 삭제하지 않는다.

`python -m obsidian_agent.group_drive <vault> --automation-id obsidian-drive --folder-id <folder> status`로 현재 설정과 대상에 해당하는 과거 검증 기록을 조회한다. 근거는 볼트의 `.obsidian_agent/group-drive-status/`에 저장된다. 실제 원격 파일 존재 여부와 복원 가능 여부는 이후 달라질 수 있다. 복원할 때는 원하는 JSON을 볼트 밖에 내려받고 [그룹 설정 복원 절차](project-groups.md#그룹-설정-백업과-복원)를 따른다.

## 범위와 실행 조건

현재 볼트의 `.obsidian_agent/drive-backup.json`에 승인된 기본 정책이 있다. 새 프로젝트 등록은 기록 설정과 Drive 대상 편입을 같은 등록 파일 쓰기로 처리한다. 반복 등록은 중복 예약을 만들지 않으며, 기존 미편입 프로젝트는 조회만으로 편입되지 않는다. 설정 응답의 `drive_backup.enrolled`와 `eligible_for_scheduled_backup`은 기존 예약의 대상이라는 뜻이다. 업로드·복구 완료는 별도 검증 필드로 확인한다. 최초 업로드는 다음 예정 실행에 수행되며 즉시 업로드를 뜻하지 않는다.

프로젝트 ZIP은 해당 프로젝트의 수집 원문·receipt·노트·일반 첨부·보존 사본과 등록 설정을 담는다. 일일 저장 모드에서는 선택한 프로젝트의 서비스 연결만 포함한다. Drive 정책이 있으면 폴더와 예약 식별자, 활성화 여부와 신규 등록 기본값도 담는다. 같은 경로 아래에 따로 등록한 다른 프로젝트는 제외한다. 지원하는 Obsidian 기본 설정과 배포본에 있는 MCP 안내 문서는 참고용이며 자동으로 적용하지 않는다.

다른 프로젝트의 원문, 수집하지 않은 대화와 첨부, 레거시 훅 데이터베이스, 재생성 가능한 인덱스, PC별 설정 파일과 인증 파일, 설치 프로그램, 훅 설치 상태는 제외한다. 원문이나 메모에 사용자가 직접 적은 비밀정보는 삭제하지 않으므로 백업 폴더의 접근 권한을 제한한다. 수집된 MCP 텍스트가 서비스 원문과 일치하는지는 별도 미검증이다.

앱의 이 대화에 연결된 예약 작업이 매일 21:00 Asia/Seoul에 실행한다. PC와 앱이 실행 중이고 연결된 Drive를 사용할 수 있어야 한다. 앱이 꺼져 있는 동안의 실행이나 매 대화 즉시 백업을 보장하지 않는다. 예약 등록과 실제 예약 실행 성공은 별도로 확인한다.

2026-10-19 최초 수동 실행: ZIP 752,423바이트, 수집178건, 출처 링크155개. 원격 재다운로드 SHA256 일치 및 새 폴더 복구 확인. Drive 파일 ID `1D9_8yHaCSSk-Bdvp6TnuCnkbrPrLLN2K`.

설치했던 Google Drive 132.0.0.0은 2026-10-19 사용자가 삭제했다고 확인했다. 이 백업 경로는 데스크톱 앱을 사용하지 않는다.
