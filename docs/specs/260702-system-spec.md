---
title: MCP Agent Brain — 시스템 스펙 (스택 · 버전 · 역할 · 프로그래밍 컨셉)
date: 2026-07-02
status: spec (구현 전 — 검수 대기)
based_on:
  - plans/260702-MCP-brain-impl-plan.md
  - plans/260702-MCP-brain-plan.md
rules: braindumps/general_coding_rules.md
---

# MCP Agent Brain — 시스템 스펙

> 구현(`src/`) 착수 전 확정하는 스택 스펙. **버전 선택 원칙: agent-system-v3에서 실제로 함께
> 돌아가고 있는 검증된 조합을 그대로 계승**하고(호환성 실증 완료), 이 시스템에 처음 들어오는
> 의존성(mcp, alembic, typer)만 신규로 핀한다. 투기적 메이저 업그레이드는 하지 않는다.

---

## 0. 컴포넌트 ↔ 스택 한눈에

| 컴포넌트 (impl plan §2) | 언어/런타임 | 핵심 스택 | Phase |
|---|---|---|---|
| `brain_core` (데이터 코어) | Python | SQLAlchemy + Alembic + pgvector + LangChain(RAG부만) | 0 |
| `mcp_server` (도구 표면) | Python | mcp SDK (FastMCP) | 1 |
| `brain_cli` + `hooks/` (강제) | Python + POSIX sh | Typer, git CLI | 1 |
| `read_api` (웹 급전) | Python | FastAPI + Uvicorn | 2 |
| `web` (읽기 전용 뷰) | TypeScript | React + Vite + React Flow + Zustand | 2 |
| 저장소 | — | PostgreSQL 16 + pgvector 확장 | 0 |

`brain_core`는 `fastapi`/`langgraph`/`mcp`를 import하지 않는다(§2 경계 규칙). 소비자 3종(mcp_server/brain_cli/read_api)이 같은 `DATABASE_URL` + collection `brain_memory`를 공유한다.

---

## 1. 저장소 계층

| 스택 | 버전 | 근거(호환) | 역할 |
|---|---|---|---|
| PostgreSQL | **16.x** (이미지 `pgvector/pgvector:pg16`) | v3 prod에서 검증. pgvector 프리번들 | **단일 진실 원본**: `nodes`/`edges` 그래프 + `content` 원문(text/TOAST) + 벡터 인덱스 전부 |
| pgvector (확장) | **0.7+** (pg16 이미지 동봉) | v3 prod에서 검증 | 384-dim 임베딩 저장/코사인 유사도 검색. Postgres 확장이라 별도 DB 아님 |
| Docker Compose | **v2** | v3 배포에서 검증 | db(+web/read_api) 컨테이너. MCP·CLI·훅은 호스트 프로세스 |

**주요 프로그래밍 컨셉**: 단일 진실 원본(single source of truth — md/벡터는 재생성 가능한 파생물), 인접 리스트 그래프 모델(간선당 행 1개, 리스트-인-셀 금지), TOAST(장문 text 자동 압축/분리), CHECK 제약으로 enum 강제, B-tree/GIN/tsvector 인덱스, plpgsql 트리거(`updated_at`), 낙관적 캐시 무효화(ETag = `max(updated_at)`).

## 2. `brain_core` — 데이터 코어 (Python)

| 스택 | 버전 | 근거(호환) | 역할 |
|---|---|---|---|
| Python | **3.12+** (개발 기준 3.13) | v3 `requires-python>=3.12`; 호스트 venv 3.13에서 전 의존성(torch 포함) 검증 | 전 백엔드 런타임 |
| SQLAlchemy | **>=2.0.30** | v3 검증 | ORM(Declarative) + `nodes`/`edges`/`settings` 모델, Session 관리 |
| Alembic | **>=1.13** (신규) | SQLAlchemy 2.x 공식 페어 | 스키마 마이그레이션(§1 DDL, CHECK/트리거 포함). v3는 `create_all`만 썼음 → 신규 도입 |
| psycopg[binary] | **>=3.2** | v3 검증 | Postgres 드라이버 (psycopg3) |
| pgvector (py) | **>=0.3** | v3 검증 | vector 타입 바인딩 |
| pydantic | **>=2.8** | v3 검증; mcp SDK도 pydantic 2 요구 | DTO/검증 (도구 반환·config) |
| unidiff | **>=0.7.5** | v3 검증 | `diff_ingest.parse_diff` — 커밋 diff → code/test 노드 |
| python-dotenv | **>=1.0** | v3 검증 | `BRAIN_*` env 로딩 (`config.py`) |
| langchain-core / -text-splitters | **>=0.3** | v3 검증 | RAG 청킹·Document 추상 (`memory.py`) |
| langchain-postgres | **>=0.0.12** | v3 `[rag]`에서 검증 | PGVector 벡터스토어 (collection `brain_memory`) |
| langchain-huggingface | **>=0.1** | v3 `[rag]`에서 검증 | HuggingFaceEmbeddings 어댑터 |
| sentence-transformers | **>=3.0** (호스트 실측 5.6.0) | v3 호스트에서 torch 2.12와 검증 | `all-MiniLM-L6-v2` 로컬 임베딩(384d, RTX 3060 Ti) |
| numpy | **>=1.26** | v3 검증 | DeterministicEmbeddings(오프라인 테스트용) |

**제외(의도적)**: `langgraph`/`langgraph-checkpoint-postgres`(executor 폐기), `langchain-anthropic`/`langchain-openai`(직접 completion 없음), `fastapi`(코어 경계 밖).

**주요 프로그래밍 컨셉**: 계층 분리 + 의존성 역전(Session을 명시 인자로 받는 순수 함수 — DI, 전역 상태 금지), 경계에서의 I/O 격리(코어 로직 순수), 멱등 upsert(`cr:{path}` 합성 id — 같은 diff 재적용 = no-op), 마이그레이션-as-code, 이중 백엔드 동형화(CHECK를 ORM `__table_args__`에도 선언 → SQLite 테스트가 Postgres 제약을 재현; v3 VARCHAR(64) 교훈), 무제한 text 컬럼(NFR4), 12-factor config(env).

## 3. RAG 파이프라인 (brain_core 내)

| 항목 | 선택 | 역할 |
|---|---|---|
| 임베딩 모델 | **all-MiniLM-L6-v2** (384d, HuggingFace 로컬) | `remember`/`recall` 의미검색. 무료·오프라인·로컬 GPU |
| 테스트 임베딩 | **DeterministicEmbeddings** (numpy, v3 리프트) | GPU/다운로드 없는 결정적 단위 테스트 |
| 벡터스토어 | **PGVector** (같은 Postgres) | 청크 + embedding + `cmetadata.node_id` 역참조 |

**주요 프로그래밍 컨셉**: 임베딩/벡터 유사도 검색, 청킹(안정 chunk id `{node_id}:{i}`), **delete-then-reinsert 재인덱싱**(축소 콘텐츠의 stale chunk 방지, NFR2), 캐시-as-파생데이터(벡터는 언제든 원문에서 재생성), 지연 싱글턴(`_LazyMemory` — 실패를 캐시하지 않음), NaN 가드(한국어 영벡터 회귀 방지).

## 4. `mcp_server` — 에이전트 도구 표면

| 스택 | 버전 | 근거(호환) | 역할 |
|---|---|---|---|
| mcp (공식 Python SDK) | **>=1.2,<2** — **lock: 1.28.1** (Phase 1 설치 실측, `pip check` clean) | pydantic 2 기반 | FastMCP 서버 — 18개 도구(`ensure_project`…`ingest_document`…`get_graph`) 노출, stdio transport |

**주요 프로그래밍 컨셉**: 도구 기반 에이전트 인터페이스(MCP 프로토콜), 얇은 어댑터(도구는 `brain_core` 함수를 감쌀 뿐 새 로직 금지), 스키마 검증(파라미터/반환), 부작용 계약(쓰기 → 지식이면 즉시 재인덱싱), cwd 기반 컨텍스트 auto-감지(git remote → 프로젝트).

## 5. `brain_cli` + 훅 — 결정적 강제

| 스택 | 버전 | 근거(호환) | 역할 |
|---|---|---|---|
| Typer | **>=0.12** — **lock: 0.26.8** (Phase 1 설치 실측, `pip check` clean) | Click 8 기반, py3.12+ 호환 | `brain record-commit / check-sync --engine / recall / session-context / sync-md` |
| POSIX sh 런처 | — | Claude/Codex 양쪽 실행 | `.brain/hooks/*.sh` 얇은 런처(로직은 CLI에 → Codex 해시-신뢰 재승인 최소화) |
| git CLI | 시스템 git | v3 `git/repo.py` 검증 | `diff_of_commit`/`head_sha` — 커밋 diff 캡처 |

**주요 프로그래밍 컨셉**: 강제-as-code(기록을 모델 선택이 아닌 행동의 부작용으로), 이벤트 기반 라이프사이클 훅(SessionStart/UserPromptSubmit/PostToolUse/Stop/PreToolUse), exit-code 계약(Claude Stop=exit 2) vs 구조화 JSON(Codex force-continue) — **전략 패턴**(`--engine` 출력 어댑터, 판정 로직 공유), 가드 클로즈, escape hatch(NFR6 — 훅 off 경로/실패 시 안전 통과).

## 6. `read_api` — 웹 급전 (Phase 2)

| 스택 | 버전 | 근거(호환) | 역할 |
|---|---|---|---|
| FastAPI | **>=0.115** | v3 검증 | read-only GET(`/graph`, step detail) + ETag |
| Uvicorn[standard] | **>=0.30** | v3 검증 | ASGI 서버 |

**주요 프로그래밍 컨셉**: read-only API(쓰기 표면 0), HTTP 조건부 GET/ETag 캐싱, **교차 프로세스 캐시 무효화**(ETag를 in-process 카운터가 아닌 DB 파생값 `max(updated_at)`으로 — MCP/CLI 외부 쓰기도 감지), CORS 미들웨어.

## 7. `web` — 읽기 전용 뷰어 (Phase 2, **미니멀 신규** — 검수에서 v3 lift 대신 승인)

> 구현 시 변경(사용자 선택): v3 프론트 lift가 아니라 **신규 미니멀 뷰어**(~10파일).
> strip 대상(cockpit/governance/channel/autonomy/plan/goal)이 절반 이상이라 KISS 우선.
> 그에 따라 **zustand / react-router 미채택**(단일 페이지 + React hooks로 충분, YAGNI).

| 스택 | 버전 | 근거(호환) | 역할 |
|---|---|---|---|
| Node.js (빌드) | **20+ (실측 22)** | 호스트 실측 | Vite 빌드/테스트 런타임 |
| React / react-dom | **18.3.x** | v3 검증 조합 계승 | 뷰 렌더 (App/Board/Map/TaskDetail) |
| @xyflow/react (React Flow) | **^12.3** | v3 검증 | 티켓 지도(nodes/edges 렌더) |
| Vite | **^5.4** | v3 검증 | 번들러/dev 서버 |
| TypeScript | **~5.5** | v3 검증 | 정적 타입 |
| Vitest + Testing Library(+user-event) + jsdom | **^2 / ^16(^14) / ^25** | v3 검증 | 뷰어 테스트 (8 tests) |

**주요 프로그래밍 컨셉**: 단방향 데이터 흐름(React hooks state), 폴링+조건부 GET(1.5s, ETag/304, visibility 게이팅), 순수 셀렉터(`graph.ts` — ticketOrder/childrenOf/layout), 결정적 레이아웃(saved pos > computed), 읽기 전용 표면(쓰기 컨트롤 0 — 테스트로 보증), React 자동 이스케이프(diff 렌더 XSS 안전).

## 8. 테스트 스택 (전 Phase)

| 스택 | 버전 | 역할 |
|---|---|---|
| pytest | **>=8.3** | 단위(인메모리 SQLite + StaticPool) + 통합(실 Postgres) |
| httpx | **>=0.27** | read_api 테스트 클라이언트 |
| pgvector/pgvector:pg16 (compose) | — | 통합 잡: NFR4·트리거·CHECK는 **반드시 Postgres에서** 검증 |
| tests/engine_equiv 하니스 | 자체 | Claude/Codex payload 주입 → 정규화 후 스냅샷 동일 assert(FR10) |

**주요 프로그래밍 컨셉**: 테스트 피라미드(단위 70/통합 20/E2E 10), AAA, F.I.R.S.T(결정적 임베딩으로 오프라인 반복 가능), 골든/스냅샷 테스트(휘발성 필드 정규화), 이중 백엔드 패리티(SQLite green ≠ Postgres green — v3 교훈), capability probe(Codex 차단 능력 실검증).

---

## 9. 검수 요청 — 확인이 필요한 가정 5개

1. **Python 3.12+(기준 3.13)**: v3 호스트 venv(3.13)에서 전 스택 검증됨. 3.14는 테스트용으로만 확인됨 → 개발 기준을 3.13으로 잡는 데 동의하는지.
2. **React 18.3 유지**: v3 실물이 18.3.1(문서 일부에 19 언급이 있었으나 실코드는 18.3). 리프트 원칙상 업그레이드 없이 감. 19로 올리려면 별도 마이그레이션 태스크.
3. **mcp SDK `>=1.2,<2`**: 이 시스템 유일의 미검증 신규 축. Phase 0 착수 시 실제 설치 + `pip check`로 정확 버전 lock(스펙 갱신) 예정.
4. **버전 핀 방식**: coding rules §10은 "프로덕션 exact pin"인데, 이 단계는 스펙이므로 **호환 하한(>=)** 으로 명시하고 lock 파일(`pip freeze` / `package-lock.json`)로 exact pin을 잡는 2단계 방식. 동의하는지.
5. **web/read_api는 Phase 2**: 스펙엔 포함하되 `src/` 초기 구현(Phase 0-1)에서는 백엔드만. 순서 동의하는지.

> 검수 승인 시: Phase 0(`brain_core` 분리 + 스키마)부터 impl plan §6 순서로 구현 착수.
> 버그 픽스 발생 시 `docs/bugs/`에 원인/결과/솔루션/근거 기록(운영 룰).
