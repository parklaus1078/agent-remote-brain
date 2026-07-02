# MCP 서버가 "Failed to connect" — bootstrap의 소리 없는 DB 대기

## 증상 (결과)
`claude mcp list`에서 agent-brain이 `✘ Failed to connect`. 수동 스폰하면
프로세스는 살아있는데(stderr 無) initialize에 영영 무응답. 공식 SDK 클라이언트
프로브도 동일하게 타임아웃.

## 원인 (3중 연쇄 — faulthandler 스택 덤프로 확정)
1. **stale `.env`**: 사용자가 db를 5433→5432로 옮기며 `POSTGRES_PORT`만 바꾸고
   `.env`의 `DATABASE_URL`은 5433으로 남음. 5433은 connection refused가 아니라
   **timeout으로 죽는 포트**였음.
2. **find_dotenv의 editable-설치 동작**: `load_dotenv()`는 호출 파일 기준으로
   상향 탐색한다. editable 설치라 `config.py`가 리포 안(src/brain_core/)에
   있으므로 **어느 cwd에서 실행해도** 리포의 `.env`(=stale 5433)를 찾아 로드.
   (셸에 `DATABASE_URL` export가 있으면 그게 우선이라 사용자 터미널에선 재현
   안 되고, export 없는 환경 — claude 헬스체크 등 — 에서만 터짐.)
3. **psycopg 기본 무한대(~2분) 접속 대기**: bootstrap의 스키마 존재 검사
   (`sa.inspect(engine).get_table_names()`)가 5433에 붙으려다 소리 없이 대기 →
   `mcp.run()` 도달 전이라 initialize 무응답 → 클라이언트에겐 "연결 실패"로만
   보임. 진단 정보 0.

faulthandler 스택: `bootstrap → engine.connect → psycopg wait_conn →
selectors.select`에서 정지 — mcp 계층 문제가 아니었음.

## 선택한 솔루션
1. `.env`의 `DATABASE_URL`을 실제 포트(5432)로 정정 (즉효).
2. **fail-fast (재발 계급 차단)**: `_make_engine`이 Postgres URL에
   `connect_timeout=5`를 기본 적용 — 도달 불가 DB는 5초 안에 명시적 예외로
   드러난다. stdio로 물리는 프로세스(MCP)에서 "조용한 행"은 최악의 실패 모드.

## 그 솔루션을 택한 이유
- `.env` 정정만으로는 같은 계급의 사고(포트 이사, DB 다운, 방화벽 drop)가
  다시 "무응답 + 진단 0"으로 나타난다. 근본 결함은 **무한 대기가 오류를
  삼키는 것**이므로 타임아웃이 본질 수정.
- 대안(bootstrap에서 검사 제거)은 "Postgres 스키마는 Alembic 소유 — 없으면
  즉시 실패" 계약(NFR1 계열)을 포기하게 되어 기각. 검사는 유지하되 빨리
  실패하게 만드는 쪽이 옳다.
- 부수 발견: editable 설치의 `.env` 상향 탐색은 호스트 프로세스(훅/CLI)의
  설정 폴백으로 **유용**하므로 유지하고, README에 우선순위(셸 env > 리포
  .env > 기본값)를 명문화.

## 검증
- SDK 프로브: initialize 왕복 + 도구 17종 목록 ✓
- `~/projects/SQewL`에서 `claude mcp list` → `✔ Connected`
- 회귀: 백엔드 103 passed (connect_timeout은 sqlite 경로 무영향)
