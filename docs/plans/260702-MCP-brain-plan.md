---
title: MCP Agent Brain — Plan (system overview)
date: 2026-07-02
status: plan (pre-implementation)
based_on:
  - braindumps/260701-MCP-brain-rough-1.md
  - braindumps/260701-MCP-brain-rough-2.md
  - braindumps/260701-MCP-brain-rough-3.md
next: 상세 구현 계획서(detailed implementation plan) — 별도 문서
---

# MCP Agent Brain — Plan 문서

> rough 1/2/3에서 확정한 방향을 하나의 계획으로 종합한다. 이 문서는 **무엇을 왜 만드는가**
> (구조 · 유저플로우 · 기술스택 · 요구사항 · 실제 이득)까지다. **어떻게 단계별로 구현하는가**
> (스키마 DDL 최종본 · 도구 시그니처 · 훅 코드 · Phase 태스크/일정)는 **다음 문서(상세 구현 계획서)**로 넘긴다.

---

## 1. 한 줄 정의

CLI 에이전트(Claude Code / Codex)를 **주인공**으로 두고, 대화로 하는 기획·구현·버그픽스·개선이
**자동으로 프로젝트/티켓/태스크로 추적**되며 결정이 **RAG로 기억**되는 시스템. 강제는 **훅**이,
저장은 **Postgres 단일 원본**이, 시각화는 **읽기 전용 웹 보드/지도**가 맡는다.
(기존 agent-system-v3의 "웹앱이 에이전트를 subprocess로 구동"하는 모델을 뒤집는다.)

---

## 2. 전반적인 시스템 구조

### 2.1 컴포넌트 (5 + 파생)

```
┌───────────── 에이전트 CLI (Claude Code / Codex) ─────────────┐
│  당신과 대화 · 실제 코드 편집 · git  (= 실행 엔진 그 자체)      │
└───────┬───────────────────────────────────────┬─────────────┘
        │ MCP (도구 호출)                         │ 라이프사이클 훅 이벤트
        ▼                                         ▼
┌────────────────┐                    ┌──────────────────────────────┐
│  MCP 서버 (앱)  │                    │  훅 세트 (결정적 강제)          │
│ 도구 노출+로직  │                    │  SessionStart→부팅 컨텍스트     │
│ store/memory    │                    │  UserPromptSubmit→recall 주입   │
│ 직접 호출       │                    │  PostToolUse(commit)→자동 기록  │
└───────┬────────┘                    │  Stop→미기록 차단(check-sync)   │
        │                             └───────────────┬──────────────┘
        │        ┌────────────────────────────────────┘ brain CLI(같은 서비스/DB)
        ▼        ▼
┌──────────────────────────────────────────────┐
│           Postgres (단일 원본)                 │      (단방향 export, on-write)
│  nodes/edges(+text,jsonb)  ·  pgvector 임베딩  │ ───────▶ markdown (Obsidian/백업)
└───────────────────────┬──────────────────────┘
             읽기 전용    ▼
        웹 보드 / 티켓 지도 (React 뷰; 실시간 반영)
```

| 컴포넌트 | 책임 | 재사용(v3) |
|---|---|---|
| **에이전트 CLI** | 대화·코드 편집·커밋 = executor 그 자체 | — (백엔드 executor 폐기) |
| **MCP 서버** | 에이전트용 도구 노출 + 비즈니스 로직 + Postgres 직접 호출 | `store.py`/`memory.py` 서비스 |
| **훅 세트 + `brain` CLI** | "어차피 하는 행동"에 걸어 결정적 기록/차단. 엔진-중립 스크립트 | `diff_ingest.py`(커밋→노드) |
| **Postgres(+pgvector)** | 단일 원본: 그래프 상태 + 원문 text + 벡터 인덱스 | 스키마/그래프 모델 |
| **웹 보드/지도** | 같은 그래프를 read-only로 실시간 표시 | React 프론트 전체 |
| (파생) **markdown** | 사람이 읽는 미러/백업. 단방향 export | `promotion.py` |

### 2.2 데이터 모델 (요지)

- 계층 **Project → Ticket → Task** + 지식 **Decision/Note** + 링크 **Code/Test**, 전부 `nodes`+`edges` 단일 그래프.
- 질의 대상(project_id/kind/status/ordering)은 **컬럼**, 유연 메타는 `jsonb`, 장문 원문은 `text`(TOAST).
- 임베딩은 **같은 Postgres**의 pgvector(청크 text + vector + node_id 역참조). 원문 변경 시 **쓰기 경로에서 즉시 재인덱싱**.
- 태스크 라이프사이클(칸반) = `backlog → in_progress → review → done` (+ `blocked`). transient "executing" 없음 → 크래시-stuck 구조적 소멸.
- **앵커: git 브랜치 = 티켓.** 불일치 시 `set_active_ticket`으로 활성 티켓 명시 보정.

### 2.3 강제(enforcement) 원리 — 엔진 중립

기록을 **모델의 선택**이 아니라 **행동의 부작용**으로. 한 벌의 `brain` 스크립트를 Claude/Codex 양쪽에 등록.

| 목적 | Claude Code | Codex CLI | 효과 |
|---|---|---|---|
| 부팅 컨텍스트 | `SessionStart` | `SessionStart` | 활성 프로젝트/티켓/열린 태스크/최근 결정 주입 |
| RAG 주입 | `UserPromptSubmit` | `UserPromptSubmit` | `recall(prompt)` top-k 자동 주입 |
| 커밋→자동 기록 | `PostToolUse`(Bash git commit) | `PostToolUse`(Bash git commit) | diff 인제스트 → 태스크/코드 링크 |
| 미기록 차단 | `Stop`(exit 2) | `Stop`(force-continue JSON) | 편집했는데 미기록이면 턴 종료 차단 |
| 편집 가드(선택/엄격) | `PreToolUse`(Edit/Write) | `PreToolUse`(apply_patch) | 티켓 없으면 편집 deny |

차이는 두 곳뿐(편집 도구 이름, Stop 차단 포맷) → `brain check-sync --engine`로 흡수. 판정 로직은 공유.

---

## 3. 유저플로우

### 3.1 핵심 루프 (한 티켓)

```
$ git switch -c feature/card-input     # 브랜치 = 티켓
$ claude                                # 또는 codex — 같은 브레인
  [SessionStart] 프로젝트 auto-감지, 티켓=feature/card-input(신규), 최근 결정 3건 주입
> 콘텐츠 입력 폼 만들자. 스키마부터.
  [UserPromptSubmit] recall("콘텐츠 입력 스키마") → 과거 결정 주입
  [스킬] add_task("스키마 정의"/"입력 폼"), set_task_status(스키마, in_progress)
  (에이전트가 schema.py 작성)  $ git commit -m "define content schema"
  [PostToolUse] diff 인제스트 → code 노드 링크 → 태스크 done
> 오늘 여기까지.
  [Stop] check-sync 통과(커밋·태스크 정합) → 종료 허용
# 웹 보드: feature/card-input 티켓에 '스키마 정의' done, '입력 폼' backlog 실시간 표시
```

### 3.2 대표 플로우 목록

| # | 상황 | 흐름 |
|---|---|---|
| F1 | 새 세션 진입 | cwd로 프로젝트 auto-감지 → 활성 브랜치=티켓 → 열린 태스크+최근 결정 주입 |
| F2 | 기획/방향 결정 | recall로 과거 확인 → 방향 정해지면 `remember`로 결정 기록(+즉시 인덱싱) |
| F3 | 구현 | 티켓 없으면 브랜치 파서 생성 → `add_task`로 분해 → 구현·커밋(자동 기록) |
| F4 | 막힘/리뷰 | `block_task(reason)` 또는 status=`review`(사람 확인 원할 때만) |
| F5 | 엔진 교차 | Codex로 이어받아도 같은 Postgres/훅 → 티켓·결정·태스크 그대로 |
| F6 | 조회 | 웹 보드/지도에서 프로젝트별·크로스 프로젝트 상태 실시간 확인 |
| F7 | 종료 | Stop 훅이 "편집했는데 미기록"이면 차단, 정합이면 종료 허용 |

### 3.3 리뷰(HITL) — 전용 게이트 없음

승인은 **대화로** ("응/고쳐"). 사람이 꼭 눈으로 확인하고 싶은 태스크만 `review` 컬럼에 세워둔다.
(v3의 전용 리뷰 게이트/lifecycle interrupt 폐기.)

---

## 4. Suggested Tech Stack

| 층 | 선택 | 근거 |
|---|---|---|
| **DB** | PostgreSQL 16+ / `pgvector` 확장 | 단일 원본(그래프+text+vector). pgvector는 별도 DB 아님 |
| **ORM/마이그레이션** | SQLAlchemy 2.x + Alembic | v3 모델 재사용, 스키마 진화 관리 |
| **임베딩** | `sentence-transformers` · **all-MiniLM-L6-v2**(384d) · HuggingFace · 로컬 GPU(RTX 3060 Ti) | 무료·오프라인·하드웨어 내 구동(검증 완료) |
| **벡터스토어** | LangChain PGVector (`langchain-postgres`) | 쓰기-시 재인덱싱, 안정 청크 id upsert |
| **MCP 서버** | Python + 공식 MCP SDK(FastMCP) | 에이전트가 붙는 앱. store/memory 직접 호출 |
| **`brain` CLI** | Python(Typer/Click), 얇은 런처 | 훅이 부르는 결정적 커맨드. 로직은 바이너리에(재신뢰 최소화) |
| **훅** | Claude(`.claude/settings`) + Codex(`hooks.json`/`[hooks]`) | 같은 런처, 등록만 이원화 |
| **스킬** | `project-tracker`(Claude 스킬 + Codex/AGENTS.md) | "의도"만. 강제는 훅 |
| **웹 뷰** | React 19 + Vite + Zustand + React Flow(@xyflow/react), read-only | v3 프론트 리프트 |
| **읽기 API** | 얇은 FastAPI(그래프 read 전용) 또는 MCP read 도구 | 웹 뷰 급전 |
| **Export** | markdown on-write (`promotion.py`) | Obsidian 미러/백업, 스케줄러 불요 |
| **Ops** | docker-compose(Postgres), MCP+훅은 호스트 | v3 배포 교훈 재사용 |

> v3에서 **리프트**: store(nodes/edges CRUD·ordering), diff_ingest, memory+embeddings+pgvector,
> promotion(md), 웹 프론트, 이번에 고친 무제한 id·벡터 동기화.
> **폐기(strip)**: executor/`_sim_write`, lifecycle StateGraph/interrupt/resume, async 워커/exec lock,
> intent-router/steer/채널, per-point model-routing 거버넌스. (엔진 선택은 "어떤 CLI를 켜느냐"로 남음.)

---

## 5. 요구사항 (Requirements)

### 5.1 기능 요구 (FR)
- **FR1** cwd의 git remote/경로로 **프로젝트 auto-감지**(`ensure_project`).
- **FR2** 티켓 CRUD + **branch=ticket 앵커** + `set_active_ticket` 오버라이드 + 우선순위(`ordering`).
- **FR3** 태스크 CRUD + 라이프사이클(`backlog/in_progress/review/done/blocked`) + `block/unblock`.
- **FR4** **커밋→자동 태스크 기록** + 코드/테스트 링크(diff 인제스트).
- **FR5** **미기록 턴 종료 차단**(편집·커밋 있었는데 대응 태스크 없으면 Stop 차단).
- **FR6** `remember`(원문 저장+즉시 인덱싱) / `recall`(의미검색) + **UserPromptSubmit 자동 주입**.
- **FR7** **SessionStart 부팅 컨텍스트** 주입(프로젝트/활성 티켓/열린 태스크/최근 결정).
- **FR8** 읽기 전용 웹 보드/지도 **실시간 반영**(같은 그래프 소스).
- **FR9** markdown **단방향 export**(on-write).
- **FR10** **엔진 동등성**: 같은 훅 스크립트로 Claude/Codex 동일 동작.

### 5.2 비기능 요구 / 불변식 (NFR)
- **NFR1** 진실의 출처 = **Postgres 하나**. md/벡터는 재생성 가능한 파생물.
- **NFR2** 원문 변경 시 **쓰기 경로에서 즉시 재인덱싱**(배치 금지).
- **NFR3** 강제는 **훅(결정적)**, 스킬/CLAUDE.md는 의도만.
- **NFR4** id/ref 컬럼 **길이 제한 금지**(text) — v3의 VARCHAR(64) 오버플로 교훈.
- **NFR5** 임베딩 **로컬·오프라인·무료**, 현 하드웨어 내 구동.
- **NFR6** **escape hatch**: 훅 차단이 사용자를 완전히 가두면 안 됨(우회/off 경로 확보).
- **NFR7** **락인 없음**: `pg_dump` + md export로 이식 가능.

### 5.3 이 문서 범위 밖 (→ 상세 구현 계획서)
스키마 DDL 최종본·마이그레이션 순서, MCP 도구별 정확한 시그니처/에러 처리, 훅 스크립트 실제 코드와
엔진별 출력 포맷, Phase별 태스크 브레이크다운/성공 기준/일정, 테스트 전략, "한 커밋 다중 태스크"
자동 분해 알고리즘(의도적 이월), 훅 없는 엔진용 래퍼 폴백.

---

## 6. 이 시스템이 실제로 개선하는 것 (bare CLI 대비)

> 합리화 없이. 먼저 **bare Claude Code / Codex CLI가 이미 주는 것**을 인정하고,
> 그것으로 **정말 안 되는 것**만 이득으로 적는다. 비용/한계도 같이 적는다.

**bare CLI가 이미 주는 것(과대포장 금지):** 대화형 에이전트 코딩, CLAUDE.md/AGENTS.md 프로젝트 지침,
`/memory`·세션 resume(`--continue`/`--resume`)·컴팩션, 훅·스킬·MCP·서브에이전트, 스크롤백/`.jsonl` 트랜스크립트.
→ **단발 작업, 한 번 만지는 레포엔 이 시스템이 과함.** bare가 더 가볍고 낫다.

그럼에도 bare CLI가 **구조적으로 못 주는** 것 = 이 시스템의 실제 이득:

1. **세션을 넘는 구조화 상태.** bare의 기억은 평문(CLAUDE.md)이거나 휘발성 트랜스크립트다. resume는
   "대화 하나"를 복원할 뿐, **프로젝트 전체의 열린 티켓·상태·의존을 질의 가능한 형태로** 남기지 못한다.
   → 내일 새 터미널을 열면 시스템이 "지금 뭐가 열려 있는지"를 이미 안다. **재오리엔테이션 비용 0.**

2. **엔진을 넘는 공유 브레인.** Claude 기억과 Codex 기억은 **서로 다른 사일로**(설정 파일도 별개)다.
   Codex로 한 티켓, Claude로 다음 티켓을 이어가면 bare에선 아무것도 안 넘어간다.
   → 같은 Postgres를 같은 훅으로 읽고 쓰므로 **엔진을 티켓 단위로 바꿔도 맥락 손실 0.**
   이건 bare 두 CLI로는 **원리적으로 불가능**하다.

3. **강제된 기록(잊을 수가 없음).** bare에선 결정/태스크가 남느냐가 "에이전트가 CLAUDE.md 갱신을
   기억했는가"에 달렸고, 몰입하면 스킵된다. → Stop 훅이 미기록 시 턴을 막고, 커밋이 자동 기록된다.
   **"좋은 작업 해놓고 근거를 잃어버리는" 실패 모드가 구조적으로 사라진다.**
   *(정직한 한계: 감지-기반이지 샌드박스가 아님. 훅 밖 직접 조작은 빠져나갈 수 있음 — rough-3 §A #1.)*

4. **검색-랭크된 과거 회수, 자동 주입.** CLAUDE.md는 통째로 로드되고 크기 한계가 있어 수백 개 결정으로
   **스케일 안 되고**, 현재 프롬프트와의 관련도로 **랭크되지도 않는다**. → RAG `recall(prompt)`가 매 턴
   **관련 top-k 결정**만 주입한다. **에이전트가 이미 내린 결정을 다시 논쟁하거나 뒤집는 일**이 준다.
   *(정직한 한계: 회수 품질은 임베딩/튜닝에 달림.)*

5. **시각 상태 모달리티(보드+인과 지도).** 터미널은 선형 텍스트라 프로젝트의 **형태**(티켓·블로커·의존
   그래프)를 한눈에 볼 방법이 없다. → 읽기 전용 보드/지도는 **같은 데이터의 새로운 뷰**다.
   트랜스크립트로는 못 주는 **블로커/의존 가시성.**

6. **포트폴리오(멀티 프로젝트) 뷰.** bare는 한 번에 cwd 하나. "내 모든 레포에 걸친 것"의 집계가 없다.
   → `list_projects`/`list_tickets` = **포트폴리오 대시보드.** 터미널 세션으로는 안 나오는 층위.

7. **의식(ceremony) 없는 추적.** 추적이 **이미 하는 git 행동(브랜치=티켓, 커밋=태스크)**에 얹힌다.
   Jira/Linear처럼 손으로 동기화하는 별도 트래커가 없다. → bare(추적 없음)보다도, 외부 트래커(수동
   동기화)보다도 **마찰이 낮다.**

8. **브라우징 가능·이식 가능한 지식.** 트랜스크립트는 스크롤백, CLAUDE.md는 파일 하나. → Obsidian
   미러된 검색 가능한 **세컨드 브레인**으로 쌓이고, 락인 없다(`pg_dump`+md).

### 6.1 정직한 비용 / 한계
- **운영 무게**: Postgres 상시 구동 + MCP 서버 유지 + 훅 신뢰(특히 Codex는 스크립트 변경 시 재신뢰).
  단발/일회성엔 순비용.
- **또 하나의 고장면**: DB 다운·훅 오발이 **턴을 막을 수 있음** → escape hatch(NFR6) 필수.
- **강제는 detection-grade**: 결심한 우회는 가능. 완전 봉쇄는 훅 없는 엔진용 래퍼로만(이월).
- **가치는 누적형**: 프로젝트 수·세션 수·이력 길이에 비례. **저사용이면 저이득**이다.

**요지:** bare CLI는 "지금 이 레포에서 이 대화"를 잘한다. 이 시스템이 더하는 건 **여러 레포·여러
세션·여러 엔진에 걸친 지속·구조·강제·회수·시각화** — bare가 원리적으로 못 주는 축이다.

---

## 7. 다음 문서 (예고)

**상세 구현 계획서**에서 다룰 것: Phase 0(데이터 계층 분리)→Phase 1(커밋→자동기록+미기록차단, Claude/Codex
동등)→Phase 2(RAG 주입+웹 뷰)→Phase 3(md export·우선순위/의존·멀티프로젝트) 각 단계의 **정확한 스키마·
도구 시그니처·훅 코드·성공 기준·테스트**. 이 plan의 구조/요구사항을 입력으로 삼는다.
