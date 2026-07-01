---
title: MCP-based Agent Brain — developed design 2
date: 2026-07-01
status: rough draft 2 (developed)
builds_on: 260701-MCP-brain-rough-1.md
---

# MCP Agent Brain — Design #2 (developed)

> rough-1의 방향(에이전트-주도 · MCP+스킬+훅 · Postgres 단일 원본)을 **구현 착수 가능한 수준**으로
> 구체화한다. 스키마 / MCP 도구 시그니처 / 훅 구현 / 강제 규칙 / 단계별 빌드 계획.

---

## 0. rough-1 대비 무엇이 더해졌나
- 추상 아키텍처 → **구체 컴포넌트 4개**(MCP 서버 · `brain` CLI · 훅 세트 · 웹 뷰) + 데이터 계층.
- "티켓/태스크" 개념 → **구체 Postgres 스키마** + 태스크 라이프사이클(칸반 컬럼) 확정.
- MCP 도구 목록 → **시그니처(파라미터/반환/부작용)**.
- 훅 "개념" → **각 훅의 입출력·차단 로직 스케치**.
- 열린 질문 일부 **결정**(아래 §1).

## 1. 확정된 결정 (rough-1 열린 질문 정리)

| 질문 | 결정 |
|---|---|
| MCP가 FastAPI를 감쌀까 대체할까 | **MCP 서버가 `store`/`memory` 서비스를 직접 호출**(HTTP 홉 제거). FastAPI는 **웹 보드용 read API로만** 남김(또는 통합). |
| 티켓 자동 생성 앵커 | **git 브랜치 = 티켓** 1순위. 브랜치가 티켓과 안 맞으면 `set_active_ticket`로 보정. |
| HITL 리뷰 게이트 | **전용 게이트 폐기.** 리뷰 = 대화("응/고쳐"). 단 사람이 확인하고 싶은 태스크용 `review` 칸반 컬럼은 유지. |
| Codex 1급? | **Phase 1은 Claude Code 전용**(훅 강제). Codex는 나중에 래퍼로. |
| 프로젝트 스코프 | MCP가 **cwd의 git remote/경로로 프로젝트 auto-감지**. |
| 실행 엔진 | **에이전트가 곧 executor.** 백엔드 executor/lifecycle 상태기계 전부 폐기. |

**불변 원칙(rough-1에서 계승):** Postgres 단일 원본(그래프+text+pgvector) · markdown은 단방향 export ·
벡터는 쓰기 시 즉시 재인덱싱 · 기록은 모델 선택이 아니라 **훅으로 강제**.

## 2. 도메인 모델 & 스키마 (Postgres)

계층: **Project → Ticket → Task**. 부가: **Decision/Note**(지식), **CodeRef/TestRef**(코드 링크).
전부 `nodes` + `edges` 단일 그래프로 표현(현행 재사용) + 지식 원문용 `content`.

### 2.1 `nodes`
```sql
CREATE TABLE nodes (
  id           text PRIMARY KEY,           -- {project}:{kind}:{n} 등 (VARCHAR 제한 금지!)
  project_id   text NOT NULL,
  kind         text NOT NULL,              -- project|ticket|task|decision|note|code|test
  title        text,                       -- 짧은 이름/라벨 (인덱스 대상)
  status       text,                       -- 아래 라이프사이클
  ordering     double precision,           -- 백로그/칸반 정렬 (재정렬 = 값만 변경)
  content      text,                       -- 장문 원문(결정/노트) — TOAST가 알아서 처리
  data         jsonb DEFAULT '{}',         -- 유연 메타(intent/acceptance/repo/branch 등)
  created_at   timestamptz DEFAULT now(),
  updated_at   timestamptz DEFAULT now()
);
CREATE INDEX ON nodes (project_id, kind, status);
CREATE INDEX ON nodes USING gin (data);   -- 유연 질의용
CREATE INDEX ON nodes USING gin (to_tsvector('simple', coalesce(content,'')));  -- 전문검색(보조)
```
- **원칙:** 질의 대상(project_id/kind/status/ordering)은 컬럼, 유연한 건 `data` jsonb, 장문은 `content` text.

### 2.2 `edges`
```sql
CREATE TABLE edges (
  id text PRIMARY KEY, project_id text, src text, dst text, kind text  -- has|subdivides|touches|tested_by|decided|blocks
);
```
Project→Ticket(`has`), Ticket→Task(`has`), Task→Code(`touches`), Task→Test(`tested_by`),
Task→Decision(`decided`), Task→Task(`blocks`).

### 2.3 태스크 라이프사이클 = 칸반 컬럼
에이전트-주도에 맞춰 **transient "executing" 제거**(에이전트가 하는 중은 스피너가 아니라 그냥 진행):

```
backlog → in_progress → review → done
                   └────→ blocked  (의존/막힘; 해소되면 복귀)
```
- `backlog`: 만들어졌으나 아직 착수 X
- `in_progress`: 브랜치에서 작업 중(= 활성 티켓의 활성 태스크)
- `review`: 사람 확인 원함(선택) — 없으면 done 직행 가능
- `done`: 완료(커밋됨)
- `blocked`: 막힘(사유는 `data.reason`)

> 크래시-stuck 문제(현행)는 "executing" 상태 자체가 사라지므로 **구조적으로 없어짐**.

### 2.4 지식 / 임베딩
- Decision/Note = `kind in (decision, note)`, 원문은 `content`.
- 임베딩: **같은 Postgres**의 pgvector 테이블. 청크(text) + embedding(vector) + `node_id`(역참조) + jsonb 메타.
- 쓰기 시 즉시 재인덱싱(안정 청크 id upsert). 벡터DB = 재생성 가능한 순수 캐시.

## 3. 컴포넌트 구성

```
┌──────── 에이전트 (Claude Code) ────────┐        ┌──────── 훅 (deterministic) ────────┐
│ 대화 + 코드 편집 + git                  │        │ PostToolUse(commit) → brain record  │
│   │ MCP 도구 호출                        │◀──────▶│ Stop → brain check-sync (차단)       │
└───┼───────────────────────────────────┘        │ UserPromptSubmit → brain recall 주입 │
    │                                             │ SessionStart → 활성 프로젝트/티켓 주입│
    ▼                                             └──────────────┬──────────────────────┘
┌────────────────┐        ┌─────────────┐                       │ 같은 DB
│  MCP 서버 (앱)  │───────▶│ store/memory│◀──────────────────────┘
│ 도구 노출/로직  │        │ 서비스(재사용)│
└────────────────┘        └──────┬──────┘
                                 ▼
                    ┌──────────────────────────┐        (단방향 export, on-write)
                    │  Postgres (단일 원본)      │───────▶ markdown (Obsidian/백업)
                    │  nodes/edges + pgvector    │
                    └────────────┬──────────────┘
                        읽기 전용 ▼
                    웹 보드/지도 (뷰; 현행 프론트 재사용)
```

- **MCP 서버**: 에이전트가 붙는 앱. 도구 노출 + 비즈니스 로직 + `store`/`memory` 직접 호출.
- **`brain` CLI**: 훅이 부르는 결정적 커맨드(`brain record-commit`, `brain check-sync`, `brain recall`, `brain sync-md`). MCP와 **같은 서비스/DB** 공유.
- **훅 세트**: 아래 §5.
- **웹 뷰**: 현행 React 보드/지도를 read-only로.

## 4. MCP 도구 표면 (시그니처)

> 반환은 요약 객체. 부작용은 전부 Postgres 쓰기 + (지식이면) 즉시 재인덱싱.

```
# 프로젝트
list_projects() -> [{id,title,openTickets,...}]
ensure_project(path|remote) -> {id,title}            # cwd 기반 auto, 없으면 생성

# 티켓 (= 보통 브랜치)
create_ticket(project, title, intent, branch?) -> {id}
list_tickets(project, status?) -> [...]
set_ticket_status(ticket, status)
reprioritize(ticket, before?)                        # ordering 조정
set_active_ticket(ticket)                            # 브랜치 앵커 보정용

# 태스크
add_task(ticket, title, intent?, acceptance?) -> {id}
set_task_status(task, status)                        # backlog|in_progress|review|done|blocked
link_code(task, path); link_test(task, path)
block_task(task, reason); unblock_task(task)

# 지식 (RAG)
remember(project, text, kind='decision', refs?) -> {id}   # content 저장 + 즉시 인덱싱
recall(query, project?, k=5) -> [{title,snippet,node_id,score}]

# 조회(뷰/스킬용)
get_ticket(ticket) -> {tasks,decisions,code,...}
get_graph(project) -> {nodes,edges}                  # 웹 뷰와 동일 소스
```

## 5. 강제 (Enforcement) — 훅 구현 스케치

핵심: **기록을 모델의 선택에서 빼내 "어차피 하는 행동"의 부작용으로.**
Claude Code 훅은 JSON을 stdin으로 받고, exit code/stdout으로 **차단·주입**한다.

### 5.1 PostToolUse — `Bash: git commit` (자동 기록)
```
입력: {tool:"Bash", command:"git commit -m ...", cwd}
로직: command가 git commit이면 →
      HEAD·diff 계산 → brain record-commit:
        - 활성 티켓(=브랜치) 확인/보정
        - 커밋을 태스크로 매핑(제목=커밋 메시지 or 활성 태스크)
        - diff-ingest(현행 로직 재사용): 파일 → code/test 노드 + link_code/tested_by
        - 태스크 status = done(or review)
결과: 모델이 "기록해줘" 안 해도 커밋만 하면 DB에 박힘.
```

### 5.2 Stop — 미기록 차단 (reconcile)
```
입력: {stop_hook_active, transcript...}
로직: brain check-sync:
      - 이번 턴에 파일 편집/커밋이 있었는데 대응 태스크가 없으면 → exit 2 + 메시지
        "작업이 티켓/태스크에 반영 안 됨. add_task/record 후 종료할 것."
      - 활성 브랜치에 티켓이 없으면 → 차단하고 "create_ticket 먼저".
결과: 기록 없이는 턴이 안 끝남 (지금 이 세션의 /goal Stop 훅과 동일 메커니즘).
```

### 5.3 UserPromptSubmit — RAG 자동 주입
```
로직: brain recall <프롬프트> → 관련 결정/노트 top-k를 additionalContext로 주입.
결과: 모델이 안 물어봐도 매 턴 과거 맥락을 갖고 시작.
```

### 5.4 SessionStart — 컨텍스트 부팅
```
로직: cwd/remote로 ensure_project → 활성 브랜치=티켓 → 그 티켓의 열린 태스크 + 최근 결정 주입.
```

### 5.5 PreToolUse — `Edit|Write` 브랜치 가드(선택, 엄격 모드)
```
로직: 활성 브랜치에 티켓이 없으면 편집 차단 → "티켓(브랜치) 먼저 만들어".
결과: "티켓 없이 코드 못 만짐" 강제(원하면 켜기).
```

### 5.6 앵커 규칙 (branch = ticket)
- 티켓 생성 시 `data.branch = <branch>` 저장. 브랜치↔티켓 1:1.
- 훅/CLI는 항상 현재 브랜치로 활성 티켓 판정. 불일치 시 `set_active_ticket`.
- main/master 브랜치 = "프로젝트 상위", 티켓 없이도 대화/기획은 허용(엄격 모드에서만 편집 차단).

## 6. 지식 파이프라인 (write path)

```
remember(text) 또는 훅의 record-commit(decision 추출)
   → nodes(kind=decision, content=text) upsert
   → 청킹 → 임베딩 → pgvector upsert(안정 청크 id)   [같은 트랜잭션/흐름]
   → (선택) sync-md: 이 노드 하나를 ~/brain/<project>/<slug>.md로 덮어쓰기(on-write)
recall(query)
   → 질문 임베딩 → pgvector 유사도 top-k → content 스니펫 반환
```
- md export는 **on-write 파일 하나 갱신**(제일 신선, 사실상 공짜). batch/스케줄러 불필요.
- md는 **읽기 미러**(Obsidian). 손편집은 다음 export에 덮어써짐.

## 7. `project-tracker` 스킬 (초안)

```md
---
name: project-tracker
description: 대화로 하는 개발을 프로젝트/티켓/태스크로 자동 추적하고 결정을 기억한다.
---
- 새 작업 대화가 시작되면: recall(주제)로 과거 결정을 먼저 확인한다.
- 접근/방향이 정해지면 remember()로 결정을 기록한다.
- 코드 작업이면: 현재 브랜치의 티켓을 확인(없으면 create_ticket=브랜치).
  작업을 add_task로 쪼개고, 착수 시 set_task_status(in_progress).
- 구현/커밋은 평소대로. (커밋 기록·코드 링크는 훅이 자동으로 한다 — 중복 호출 말 것.)
- 막히면 block_task(reason). 사람 확인이 필요하면 status=review.
- coding rules는 이 스킬/CLAUDE.md의 규칙을 따른다.
```
> 스킬은 "의도"만. **결정적 기록은 훅이** 담당(스킬이 빼먹어도 훅이 보장).

## 8. agent-system-v3에서 이관 (lift / strip)

**Lift (거의 그대로 재사용)**
- `graph/store.py`(nodes/edges CRUD, ordering, add_ticket) → MCP/`brain` 백엔드
- `graph/diff_ingest.py`(커밋→code/test 노드) → PostToolUse(commit) 훅의 알맹이
- `services/memory.py` + `embeddings.py` + pgvector → `remember`/`recall`
- `services/promotion.py`(md 쓰기) → `sync-md`(on-write)
- 웹 보드/지도 프론트 → read-only 뷰
- 이번에 고친 것들(무제한 id, 벡터 동기화)도 그대로 유효

**Strip (폐기)**
- `services/lifecycle_graph.py`(StateGraph/interrupt/resume) 전체
- `routers/lifecycle.py`의 executor 실행/async 워커/exec lock/finalize/reconcile
- `services/executor.py`, `_sim_write`
- `services/intent.py` + `routers/steer.py` + 채널(CLI 대화가 대체)
- model-routing 거버넌스 대부분(단일 에이전트 안이므로)

## 9. 단계별 빌드 계획

**Phase 0 — 데이터 계층 분리**
- store/memory를 독립 패키지로(FastAPI 의존 제거). Postgres 스키마 §2 확정 + 마이그레이션.

**Phase 1 — 최소 증명(1 사이클)** ← 여기부터 시작
- MCP 서버: `ensure_project/create_ticket/add_task/set_task_status/remember/recall`
- 훅 2개: PostToolUse(commit→record) + Stop(check-sync 차단)
- `brain` CLI(record-commit/check-sync/recall)
- 앵커: branch=ticket
- **성공 기준**: claude에서 브랜치 파고 커밋하면 → 태스크가 DB에 자동 기록 + 기록 없이는 턴 안 끝남.

**Phase 2 — 지식 + 뷰**
- UserPromptSubmit(recall 주입) + SessionStart(부팅)
- 웹 보드/지도를 새 DB에 read-only로 연결(실시간 반영 확인)
- `recall` 품질(huggingface 임베딩 + PGVector, 이미 붙음)

**Phase 3 — 마감/확장**
- md on-write export(Obsidian)
- 우선순위/의존(blocks)/멀티프로젝트 auto-감지
- (선택) Codex 지원 = 래퍼(Agent SDK)로 턴마다 record 강제

## 10. 리스크 & 미해결

- **에이전트가 우회**: 훅 밖 경로(직접 파일 조작 등)로 커밋 안 하면 기록 누락 → Stop 훅의 "편집 있었는데 미기록" 감지로 보완. 완전 봉쇄는 래퍼(Phase 3).
- **커밋≠태스크 경계**: 한 커밋에 여러 태스크가 섞이면 매핑 모호 → "한 태스크=한 커밋" 컨벤션 + 활성 태스크 힌트로 완화.
- **브랜치=티켓의 한계**: main에서 바로 작업하는 습관, 여러 티켓 동시 → 활성 티켓 명시(`set_active_ticket`)로 보정.
- **Obsidian 손편집 반영 안 됨**: 단방향 export의 트레이드오프(수용). 정말 필요하면 files-first로 전환.
- **Codex 훅 부재**: Phase 1 범위 밖. 래퍼 의존.

## 11. 부록 — 예시 세션 (end-to-end)

```
$ git switch -c feature/card-input          # 브랜치 = 티켓
$ claude
[SessionStart 훅] 프로젝트=instagram-card-news, 티켓=feature/card-input(신규),
                  최근 결정 3건 주입.
> 콘텐츠 입력 폼 만들자. 스키마부터.
[UserPromptSubmit 훅] recall("콘텐츠 입력 스키마") → 관련 결정 주입.
[스킬] add_task("스키마 정의"), add_task("입력 폼"), set_task_status(스키마, in_progress)
> (에이전트가 schema.py 작성) ... $ git commit -m "define content schema"
[PostToolUse 훅] record-commit → diff 인제스트 → code 노드 링크 → 태스크 done
> 오늘 여기까지.
[Stop 훅] check-sync 통과(커밋·태스크 정합) → 턴 종료 허용.
# 웹 보드: feature/card-input 티켓에 '스키마 정의' done, '입력 폼' backlog 실시간 표시.
```

---

**결론**: rough-1의 방향을 그대로, 이제 **어떤 테이블/도구/훅으로** 강제할지까지 내려왔다.
Phase 1(커밋→자동 기록 + 미기록 차단) 한 사이클을 먼저 세워 "정말 결정적으로 강제되는가"를
검증하고, 되면 지식/뷰/확장으로 증분한다.
