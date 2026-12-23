# 개인용 인증 중계 운영

운영 서비스는 별도 Cloudflare Pages 프로젝트에서 [고급 모드 Worker](https://developers.cloudflare.com/pages/functions/advanced-mode/)로 실행합니다. 다른 앱의 배포나 로그인 설정을 재사용하지 않습니다. 운영 주소는 `index.mjs`의 `PERSONAL_ORIGIN`과 `obsidian_agent/personal_pc.py`의 `HOST`에서 확인합니다.

- Google 개인용 데스크톱 앱의 등록값만 운영 환경 [암호화된 Secrets](https://developers.cloudflare.com/pages/functions/bindings/#secrets)에 `GOOGLE_CLIENT_ID`와 `GOOGLE_CLIENT_SECRET`으로 설정합니다. 앱 ID는 Google 승인 화면을 열 때 기기에 전달하는 공개 식별자입니다. 로그인 토큰과 개인용 등록 JSON을 저장소, CMD, 배포 폴더나 Worker 로그에 넣지 않습니다.
- `GET /v1/client`는 앱 ID만 제공합니다. 설치 프로그램이 해당 ID의 SHA-256을 확인합니다. `POST /v1/token`은 해당 앱의 PKCE 코드 교환과 갱신만 처리합니다. 사용자가 보낸 업스트림 주소나 파일, 범위, 앱 ID를 받지 않습니다. Google 요청 리디렉션은 따라가지 않습니다. 응답은 캐시하지 않습니다.
- Pages 배포는 운영 호스트에서만 동작합니다. 한 실행 인스턴스의 분당 토큰 요청 60건 제한은 순간 부하를 줄이는 용도이며 계정 전체의 사용량 보장은 아닙니다. 무료 한도가 소진되거나 Worker에서 장애가 발생하면 새 PC의 인증과 동기화가 지연됩니다. 기존 직접 인증과 로컬 기록은 독립적입니다.
- 앱 운영자에게 중요한 보안 경계는 Cloudflare 배포 권한입니다. 배포 계정에는 강력한 인증 수단을 사용하고 요청 본문, 토큰이나 로그인 코드를 남기는 로그와 분석 기능을 추가하지 마세요. 침해가 의심되면 연결을 중지하고 Google에서 앱 접근 권한과 등록 비밀값을 재검토하세요. 앱 권한 취소는 다른 기기에도 영향을 줄 수 있습니다.

## 검증 및 업데이트

1. 저장소 루트에서 `node --test worker/index.test.mjs`와 `python -m unittest tests.test_personal_pc tests.test_install_cmd`를 실행합니다. 실제 운영 설정에는 테스트용 값을 넣지 않습니다.
2. Pages에는 빈 임시 배포 폴더에 `index.mjs`만 `_worker.js`로 복사하여 올립니다. 배포 전에 계정과 프로젝트, 운영 브랜치 및 등록된 비밀값 이름을 확인합니다. 저장소 전체나 사용자 프로필을 배포하지 마세요. `wrangler.jsonc`는 별도 Workers 배포를 위한 선택적 설정입니다. 현재 Pages 배포에는 사용하지 않습니다.
3. 실제 새 기기 로그인, 갱신, 기존 동기화 폴더 조회를 확인합니다. 기존 로그인 파일이나 토큰을 중계에 넣어 시험하지 마세요.
4. 깨끗한 소스에서 `python scripts/build_install_cmd.py`를 실행합니다. 결과 파일은 `.test-tmp/Install-Obsidian-Agent.cmd`에 생성됩니다. 파일이 이미 있으면 `--output`으로 다른 새 경로를 지정하세요. `--verify` 검사 및 번들 내부의 개인 정보 유무 확인 후 검증된 CMD를 저장소 루트에 반영합니다. 소스만 변경해도 기존 CMD가 자동으로 갱신되지는 않습니다.
