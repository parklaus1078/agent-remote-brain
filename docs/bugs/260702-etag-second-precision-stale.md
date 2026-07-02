# 같은 초 내 쓰기가 ETag를 못 바꿈 — updated_at 초 단위 정밀도 (Phase 2/3)

## 증상 (결과)
`tests/test_read_api.py::test_etag_304_until_any_writer_changes_data` 실패 —
티켓 상태를 바꾼 뒤에도 `/project/p/graph`가 이전 ETag에 304를 반환.
실사용 증상으로는 **라이브 보드가 같은 초 안에 일어난 변경을 영영 못 봄**
(폴링이 계속 304를 받음). count 항은 UPDATE에선 변하지 않으므로 방어가 안 됨.

## 원인
ETag = `max(nodes.updated_at) + count`인데, `updated_at`의 ORM `onupdate`가
`func.now()`(SQL `CURRENT_TIMESTAMP`)였다. **SQLite의 CURRENT_TIMESTAMP는
초 단위 정밀도**라 같은 초 내 UPDATE는 updated_at 값이 동일 → ETag 불변.
(Postgres는 now()가 µs 정밀도 + 트리거가 있어 실질 문제가 드물지만, 단위
테스트·SQLite dev 경로에서는 항상 재현.)

## 선택한 솔루션
ORM `onupdate`를 Python-side `datetime.now(timezone.utc)`(µs 정밀도)로 교체.
INSERT의 `server_default=func.now()`는 유지(삽입은 count 항이 어차피 변함),
Postgres에서는 `trg_nodes_updated_at` 트리거가 서버 `now()`로 최종 덮어써서
외부(raw SQL) 라이터까지 일관.

## 그 솔루션을 택한 이유
- 대안 1: SQLite에만 `STRFTIME('%…%f')` dialect-분기 SQL default → 백엔드별
  DDL 분기가 늘어나는 매직. Python-side onupdate는 한 줄로 양 백엔드 동일 동작.
- 대안 2: ETag에 별도 시퀀스/버전 카운터 컬럼 추가 → 스키마+마이그레이션 확장.
  현 시점 요구(FR8: 폴링이 변경을 본다)에 과설계(YAGNI).
- 클라이언트 시계 의존은 ORM 경로뿐이고, Postgres에선 트리거가 서버 시계로
  교정하므로 다중 프로세스 순서성 우려도 실배포 경로에선 해소됨.

## 검증
수정 후 전체 스위트 green — 단위 103 passed, Postgres 포함 108 passed
(ETag 무효화·304·쓰기 메서드 부재 테스트 포함).
