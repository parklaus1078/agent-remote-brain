# ETag 값에 공백 — RFC 7232 entity-tag 문법 위반 (Phase 2)

## 증상 (결과)
라이브 스모크에서 curl로 받은 ETag가 `W/"2026-07-02 10:09:59.…:4"`처럼 **공백 포함**.
자체 read_api↔fetch 왕복은 opaque 비교라 동작했지만(단위 테스트 green),
RFC 7232의 entity-tag 문법(etagc)은 공백을 불허 — 중간 프록시/캐시가 헤더를
자르거나 재작성하면 조건부 GET(304 폴링)이 조용히 깨질 수 있는 상태였다.
실제로 셸 파싱(`cut -d' '`)이 즉시 오동작해 발견됨.

## 원인
`read_api/revision.py::project_etag`가 `f'W/"{stamp}:{count}"'`로 `str(datetime)`을
그대로 삽입 — Python datetime의 기본 문자열 표현은 날짜와 시간 사이에 공백을 쓴다.

## 선택한 솔루션
`stamp.isoformat()`(T 구분자, 공백 없음) 사용 + `stamp is None`(빈 프로젝트) 명시 처리
+ 방어적 폴백(`replace(" ", "T")`).

## 그 솔루션을 택한 이유
- 대안 1: 타임스탬프를 해시(md5)로 접기 → 디버깅 시 ETag만 보고 갱신 시각을 읽을 수
  있는 가시성을 잃음. 문제는 포맷이지 정보량이 아님.
- 대안 2: epoch float 사용 → 가독성 저하 동일, tz 처리 미묘.
- isoformat은 한 줄 수정으로 RFC 문법을 만족하면서(콜론·플러스는 etagc 허용 범위)
  사람이 읽을 수 있는 값을 유지한다.

## 검증
라이브 스모크: idle 폴링 304 → 외부 프로세스 쓰기 후 200 (ETag `W/"…T…:4"`).
백엔드 전체 스위트 103 passed 유지.
