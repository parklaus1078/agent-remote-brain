---
title: MCP-based Agent Brain — rough design 1
date: 2026-07-01
status: rough draft (braindump)
supersedes: (기존 agent-system-v3 웹앱 상호작용 모델)
---

# MCP Agent Brain — Rough Design #1

> CLI 에이전트를 **주인공**으로, 프로젝트/티켓/태스크 관리 + RAG 지식(LLM wiki)을
> MCP 서버 + 스킬 + 훅으로 붙이고, 웹 보드/지도는 그 상태를 비추는 **거울**로 만든다.

---

## 0. TL;DR

- **지금 구조**: 웹 칸반 보드가 주인공, 에이전트는 백엔드가 부리는 subprocess(하인). → 직관적이지 않음.
- **원하는 구조**: CLI 에이전트(Claude Code / Codex)와 **대화**하며 기획·구현·버그픽스·개선을 하면,
  그게 자동으로 **티켓화**되어 프로젝트별 **티켓 지도 + 칸반 보드**로 추적된다. 에이전트가 주인공.
- **방법**: `MCP 서버`(에이전트용 도구) + `스킬`(언제/어떻게) + `훅`(결정적 강제) + `웹 보드`(읽기 뷰).
- **데이터**: **Postgres 단일 원본** — 구조화 상태(그래프) + 원문(`text`) + 벡터 인덱스(pgvector)
  전부 한 DB. markdown은 **단방향 export**(사람/Obsidian용, 성능 목적 아님).
- **핵심 통찰**: "모델이 기억해서 저장 도구를 부른다"(약함)가 아니라,
  **"어차피 하는 행동(파일 편집·commit·턴 종료)에 훅을 걸어 코드가 결정적으로 기록한다"**(강함).
- **보너스**: 이 뒤집기로 지금 우리를 괴롭힌 버그 원흉(executor 실행/diff캡처/executing-stuck/
  transport 매트릭스/intent-router/lifecycle 상태기계) 대부분이 **삭제**된다.

---

## 1. 문제의식

지금(agent-system-v3)은 **웹앱이 에이전트를 구동**한다:

```
웹 UI(보드) → FastAPI 백엔드 → 백엔드가 claude-cli를 subprocess로 실행 (executor)
```

- 상호작용의 무게 중심이 보드에 있고, 에이전트는 부수적으로 느껴짐.
- 백엔드가 에이전트를 실행/관리하려다 보니 복잡도·버그가 그쪽(executor, diff-ingest,
  lifecycle StateGraph, transport 라우팅)에 집중됨.

## 2. 목표 (원하는 UX)

```
$ claude            # 컨트롤타워 MCP + project-tracker 스킬 얹은 Claude Code
> instagram 카드뉴스에 콘텐츠 입력 폼 만들자
  → (에이전트가 과거 결정 recall → 티켓/태스크 생성·갱신 → 레포에 실제 구현
     → 태스크 done → 코드 링크 → 결정 remember)
> localhost:8080 보드/지도에서 티켓·태스크가 실시간으로 차오르는 걸 봄
```

- CLI 대화가 곧 "채널". 기획/구현/버그픽스/개선을 대화로.
- 프로젝트별 **티켓 지도(인과 그래프) + 칸반 보드**로 상태 관리/추적.
- 티켓 → 태스크로 분해, 태스크 단위 추적.
- 지식은 RAG(LLM wiki)로 축적·회수.

## 3. 핵심 뒤집기 — 에이전트 주도

```
        ┌──────── 에이전트 (Claude Code / Codex) ────────┐
        │  당신과 대화 + 실제 코드 작업 (= executor)      │
        └───────────────────┬─────────────────────────┘
                            │ MCP 프로토콜 (도구 호출)
                   ┌────────▼─────────┐
                   │   MCP 서버 (앱)   │  ← 비즈니스 로직
                   │ create_ticket,    │
                   │ add_task, recall… │
                   └────────┬─────────┘
                            │
                   ┌────────▼──────────────────────────┐
                   │        Postgres (단일 원본)         │
                   │  ┌─────────────┐  ┌─────────────┐  │
                   │  │ 그래프       │  │ pgvector    │  │
                   │  │ nodes/edges │  │ 임베딩 인덱스│  │
                   │  │ + text/jsonb│  │             │  │
                   │  └─────────────┘  └─────────────┘  │
                   └────────┬──────────────────────────┘
              읽기 전용 ▼            ▼ 단방향 export (on-write)
          웹 보드/지도 (뷰)     markdown (Obsidian/백업)
```

- **에이전트 = executor**: 코드를 직접 편집/커밋. 백엔드가 claude를 돌리는 구조 폐기.
- **MCP 서버 = 에이전트용 백엔드**: 도구 노출 + 로직 + Postgres 통신.
- **웹 보드/지도 = 읽기 뷰**: 같은 그래프를 실시간으로 보여주기만.

## 4. 데이터 모델 결정 — Postgres 단일 원본

찝찝했던 "DB 이원화"는 착시였다: **pgvector는 별도 DB가 아니라 Postgres 확장**.
→ 실제로는 "Postgres 하나 + (파생) markdown 폴더".

**진실의 출처(source of truth)는 하나(Postgres). 나머지는 파생물(재생성 가능).**

### 4.1 스키마 shape (원칙)
- **관계·상태·순서·칸반/지도** → 관계형 컬럼 (`nodes`/`edges`) — 인덱스 걸어 질의.
- **각 항목의 유연/중첩 상세** → `jsonb` (예: 지금의 `node.data`). 단, 상태·프로젝트·kind·order 같은
  질의 대상은 **진짜 컬럼**으로 빼고 jsonb에 다 몰아넣지 말 것.
- **장문 원문**(결정/노트/위키) → `text` (TOAST가 자동 압축+분리 저장, ~1GB, 안 읽으면 핫쿼리 영향 X).
- **벡터 인덱스** → 같은 Postgres의 pgvector (`langchain_pg_embedding` 등: 청크 text + embedding + jsonb 메타).

### 4.2 마크다운 export
- **목적은 성능이 아니라** 사람이 읽기 / Obsidian 뷰 / 이식성(락인 없음) / 사람이 읽는 백업.
- **단방향(Postgres → md)**: Obsidian에서 손편집하면 다음 export에서 덮어써짐. 편집은 항상 에이전트/앱 → Postgres.
- **방식**: `on-write`(노트 쓸 때 그 파일만 갱신, 제일 신선·사실상 공짜) 권장. `on-demand`(동기화 버튼) 또는
  `batch`(야간 덤프)도 가능. 쓰기가 드무니 스케줄러 굳이 안 돌려도 됨. **과설계 금지.**

### 4.3 벡터 동기화 규율
- `text`(원문)가 바뀌면 그 청크를 **쓰기 경로에서 즉시 재임베딩(안정 id upsert)**. 배치로 미루지 말 것.
- 그러면 pgvector는 언제 날려도 원문에서 재생성 가능한 **순수 캐시**가 됨.

### 4.4 백업
- 단일 Postgres → `pg_dump` 하나로 그래프+원문+벡터 전부. markdown export는 사람이 읽는 보조 백업.

## 5. Enforcement — 매번 일관되게 기록시키는 법 (핵심 리스크)

순수 프롬프팅/스킬만으론 **100% 강제 불가**(LLM 확률적, 코드에 몰입하면 기록 스텝 스킵).
→ 기록을 **모델의 선택**에서 빼내 **행동의 부작용**으로 만든다.

### 5.1 훅 (결정적) — Claude Code 1급 기능
| 훅 | 강제 내용 |
|---|---|
| PostToolUse `Edit`/`Write` | 편집 파일을 활성 티켓의 태스크에 자동 기록 |
| PostToolUse `Bash: git commit` | 커밋 diff 인제스트 → 태스크 생성/갱신 + 코드 링크 (= 지금 diff-ingest 로직 재사용) |
| Stop | "방금 한 일이 티켓/태스크에 반영 안 됐으면 턴 종료 차단" |
| UserPromptSubmit | 매 프롬프트에 `recall(prompt)` 결과(과거 결정 RAG) 자동 주입 |

> 증거: 지금 이 세션도 `/goal` Stop 훅이 "조건 충족까지 종료 차단" 중이고 SessionStart 훅이
> 컨텍스트를 주입 중. 메커니즘이 이미 실증됨.

### 5.2 앵커 — 의미 판단이 필요한 "티켓 생성"
- **git 브랜치 = 티켓** (가장 깔끔): `feature/card-input` = 그 티켓, 그 위 커밋 = 태스크.
  PreToolUse 훅으로 "브랜치(=티켓) 없으면 편집 차단"으로 강제.
- 또는 세션 시작 시 활성 티켓 미설정이면 Stop 훅으로 차단.

### 5.3 3층 (강도순)
1. 스킬/CLAUDE.md — "무엇을"(의도). 소프트, 높은 준수율.
2. **훅** — 어차피 하는 행동에 결정적 기록/차단. ← 강제의 핵심.
3. 래퍼(Agent SDK) — 턴마다 코드로 "repo diff → DB 반영". 가장 확실(모델 스킵 불가).

### 5.4 CLI별 현실
- **Claude Code**: 훅 생태계 강함 → 위 강제 다 됨. 여기서 확실히 가능.
- **Codex**: MCP 도구는 되지만 훅 약함 → **래퍼(3번)** 에 더 의존.

## 6. MCP 도구 표면 (초안)

지금 `store.py` / RAG / 거버넌스 함수와 거의 1:1. 기존 FastAPI를 얇게 감싸거나 서비스 직접 호출.

- **projects**: `list_projects`, `create_project(goal)`, `get_project_map(pid)`
- **tickets**: `create_ticket(pid, title, intent)`, `list_tickets(pid)`, `set_ticket_status(tid, col)`,
  `reprioritize(tid)`
- **tasks**: `add_task(tid, label, intent, acceptance)`, `set_task_status(taskid, status)`,
  `link_code(taskid, path)`, `link_test(taskid, path)`
- **knowledge / RAG**: `remember(project, text, kind)` (원문 저장 + 즉시 인덱싱), `recall(query, k)` (의미검색)
- (map/graph 조회) `get_graph(pid)`

## 7. 스킬 (초안)

- **project-tracker**: "기획 전 `recall` → 방향 정해지면 `remember` → 작업 얘기 나오면 티켓 없으면
  `create_ticket` → 태스크로 쪼개고 → 구현하며 태스크 상태 갱신 + `link_code` → 보드 동기화 유지."
- coding rules는 CLAUDE.md/스킬 텍스트로(전엔 거버넌스 model routing이었음).

## 8. 기존 시스템(agent-system-v3)에서 — 재사용 / 폐기

**재사용 (~90%가 데이터 계층)**
- 그래프 데이터 모델(nodes/edges) + Postgres
- RAG(pgvector + 임베딩, `MemoryStore.index_text`/`recall`, `promotion` 마크다운 로직)
- 티켓 순서/백로그 로직(`ticket_order`/`next_ticket`/`add_ticket`)
- diff-ingest(커밋 → code_region/test 노드) — **훅의 알맹이로 재사용**
- 웹 보드/지도 프론트 — **읽기 뷰어로**

**폐기 (버그 원흉들)**
- 백엔드 executor(claude/codex subprocess 실행), `_sim_write` — 에이전트가 곧 executor
- lifecycle StateGraph / interrupt / resume / `_finalize_*` / async 워커 / exec lock
- intent-router / steer / 채널 (CLI 대화가 채널, NL→op는 에이전트 native)
- model-routing 거버넌스(per-point transport) 대부분
- (이번에 고친 diff-capture VARCHAR / executing-stuck reconcile 등도 대부분 executor 폐기로 무관해짐)

## 9. 열린 질문 (다음에 정할 것)

- MCP 서버: 기존 FastAPI를 **감싸는** 얇은 어댑터 vs **대체**(FastAPI를 순수 데이터+MCP 계층으로 슬림화)?
- 태스크 상태 전이 규칙(칸반 컬럼) 최소 집합 = ? (planning/executing/awaiting_review/done/blocked 그대로?)
- "티켓 자동 생성"의 앵커: branch=ticket로 갈지, 세션-활성-티켓으로 갈지.
- 리뷰/승인(HITL)을 유지할지 — CLI에선 그냥 대화로 "응/수정" (전용 게이트 불필요).
- 멀티 프로젝트 스코프: MCP가 현재 작업 디렉터리/레포로 프로젝트를 auto-감지할지.
- Codex 지원을 1급으로 둘지(→ 래퍼 필요), Claude Code 우선으로 둘지.

## 10. 다음 단계 — 최소 증명(1 사이클)

목표: **"claude에서 커밋하면 자동으로 태스크가 DB에 박히고, 기록 안 하면 턴이 안 끝난다"** 를 눈으로.

1. **MCP 서버 최소판**: `create_ticket` / `add_task` / `set_task_status` / `remember` / `recall`
   (Postgres 단일 원본, 기존 store/RAG 재사용).
2. **훅 한 쌍**: PostToolUse(`git commit` → diff 인제스트 → 태스크 기록) + Stop(미기록이면 차단).
3. **project-tracker 스킬** 1개.
4. **웹 보드는 기존 것을 읽기 뷰로** 붙여 실시간 반영 확인.
5. 앵커는 우선 **branch=ticket**로 시작.

→ 이 한 사이클이 돌면, 나머지(지도/우선순위/멀티프로젝트/Obsidian export)는 증분 확장.

---

**한 줄 결론**: 데이터(그래프+RAG)는 지금 것 재사용, 실행 엔진은 폐기.
에이전트를 MCP+스킬+훅으로 감싸 "대화 → 자동 티켓화 → 보드 반영"을 결정적으로 강제한다.
