# Alembic env.py를 일반 모듈로 import하면 크래시 (Phase 0)

## 증상 (결과)
`tests/integration/test_postgres_migrations.py::test_ddl_roundtrip_and_autogenerate_empty`가
`AttributeError: module 'alembic.context' has no attribute 'config'`로 실패.
나머지 통합 테스트 4개(레거시 remap·CHECK·긴 id·트리거)는 통과 — 스키마 자체는 정상.

## 원인
테스트가 autogenerate 비교에 쓸 `include_object` 필터를 얻으려고
`from brain_core.migrations.env import include_object`를 실행했다.
`env.py`는 **일반 모듈이 아니라 Alembic 실행 스크립트**다 — Alembic이
`context.config`/`context.configure`를 세팅한 상태에서 exec하는 파일이라,
바깥에서 import하면 모듈 최상단의 `config = context.config`가 즉시 실행되며
(컨텍스트 미구성 상태) AttributeError가 난다. 스키마 드리프트가 아니라
테스트의 import 전략 버그.

## 선택한 솔루션
필터(`include_object` + `PG_ONLY_INDEXES`/`FOREIGN_TABLES` 상수)를
`src/brain_core/migrations/filters.py`라는 **순수 importable 모듈로 분리**하고,
`env.py`와 테스트가 둘 다 그걸 import하도록 변경.

## 그 솔루션을 택한 이유
- 대안 1: 테스트에 필터 로직을 복붙 → env.py와 테스트가 드리프트하면
  "autogenerate-empty" 검증이 거짓 양성/음성이 됨 (DRY 위반, 검증 무의미화).
- 대안 2: env.py에서 `context.config` 접근을 try/except로 감싸 import-safe하게
  → 실행 스크립트에 이중 성격을 심는 매직 (Explicit over Implicit 위반).
- 선택안은 "실행 스크립트(env.py)"와 "공유 정책(filters.py)"의 책임을 분리(SRP)
  — env.py는 Alembic 전용으로 남고, 비교 정책은 한 곳에서 정의되어 테스트와
  런타임이 항상 같은 필터를 쓴다.

## 검증
수정 후 `BRAIN_TEST_PG_URL=… pytest tests/integration/` → **5 passed**
(DDL 왕복 + autogenerate diff 빈 상태 포함).
