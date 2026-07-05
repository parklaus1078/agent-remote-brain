# agent-remote-brain

CLI 에이전트(Claude Code / Codex)가 **주인공**인 프로젝트/티켓/태스크 추적 시스템.

터미널에서 에이전트와 대화하며 기획·구현·버그픽스를 하면 —
- **훅이 결정적으로 기록한다**: `git commit`이 곧 태스크가 된다(자동 생성·done·코드/테스트 링크). feature 브랜치면 **티켓조차 자동 생성**된다. 기록 없이 턴을 끝내면 Stop 훅이 차단한다. "모델이 기억해서 저장"이 아니라 **어차피 하는 행동의 부작용**으로 기록되는 게 핵심.
- **결정은 RAG로 기억된다**: `remember`로 저장된 결정이 세션 부팅 시·프롬프트마다 자동 주입된다.
- **웹 보드/지도는 읽기 전용 거울이다**: 같은 Postgres를 1.5초 폴링으로 비추기만 한다. 쓰기는 항상 에이전트 경유.

> 설계 문서: `docs/plans/260702-MCP-brain-plan.md`(왜) → `docs/plans/260702-MCP-brain-impl-plan.md`(어떻게)
> 스펙: `docs/specs/260702-system-spec.md` · 버그 로그: `docs/bugs/` · 초기 구상: `docs/braindumps/`

## 0. Quick start (Claude Code 플러그인 — 명령 3개)

```bash
claude plugin marketplace add ~/agent-remote-brain   # GitHub에 올리면 URL로
claude plugin install agent-brain@agent-brain
# 새 claude 세션에서:
/agent-brain:setup      # python env · DB(docker) · 설정파일 · 진단 원커맨드
```

끝. 이후 **아무 레포에서** `claude`를 열고 "카드 입력 폼 만들자"라고 말하면
에이전트가 티켓 생성→브랜치 분기→구현→커밋까지 알아서 하고, 보드(`localhost:3000`)에
실시간으로 차오른다. git 명령을 직접 칠 필요가 없다.

## 1. 아키텍처

```
┌──────── 에이전트 CLI (Claude Code / Codex) ─ 호스트 ────────┐
│  대화 + 코드 편집 + git  (= 실행 엔진 그 자체)                │
└───────┬──────────────────────────────┬─────────────────────┘
        │ MCP 도구 17종 (stdio)          │ 라이프사이클 훅
        ▼                              ▼
┌────────────────┐          ┌──────────────────────────────────┐
│ mcp_server      │          │ bin/brain-launcher.sh → brain CLI │
│ (FastMCP)       │          │  SessionStart→부팅 컨텍스트 주입    │
│                 │          │  UserPromptSubmit→snapshot+recall  │
│                 │          │  PostToolUse(commit)→자동 기록      │
│                 │          │  Stop→check-sync (미기록 차단)      │
└───────┬─────────┘          └───────────────┬──────────────────┘
        │        같은 DATABASE_URL 공유        │
        ▼                                    ▼
┌──────────────────────────────────────────────┐   docker compose (name: agent-brain)
│  Postgres + pgvector (단일 진실 원본)           │ ◀─ db  :5432 (POSTGRES_PORT)
│  nodes/edges 그래프 + 원문 text + 벡터 인덱스    │
└───────────────────┬──────────────────────────┘
        읽기 전용     ▼               (단방향 md export → Obsidian, BRAIN_WIKI_ROOT)
   read_api :8000  ◀── ETag 폴링 ──  웹 뷰어 :3000 (지도+칸반+diff, 쓰기 0)
```

- **db·read_api·뷰어는 컨테이너, MCP·brain CLI·훅은 호스트**(에이전트 CLI와 당신의 git 체크아웃이 호스트에 있으므로).
- 모든 프로세스는 같은 `DATABASE_URL`을 공유해야 한다(단일 원본). 설정 우선순위: **셸 env > `~/.config/agent-brain/env` > (editable 설치 시) 리포 `.env` > 기본값(in-memory SQLite)**.

## 2. 앵커 규칙 — 커밋이 어떻게 티켓/태스크가 되나

> **Ground rule: 1 프로젝트 = 1 세션, 세션은 프로젝트 루트에서 연다.**
> cwd가 모든 앵커의 뿌리다 — SessionStart 부팅 주입, recall/snapshot 스코프,
> `ensure_project` 기본 감지가 전부 세션 위치를 따른다. 예외: 프로젝트
> 생성/부트스트랩은 어디서든 `ensure_project(path=…)` 명시로 가능하고, 세션 중
> 다른 레포로 cd하면 훅 앵커도 따라간다(의도 없인 하지 말 것).

| 상황 | 동작 |
|---|---|
| feature 브랜치 + 티켓 존재 (`data.branch` 일치) | 커밋 → 그 티켓의 태스크로 기록 (in_progress 태스크가 있으면 거기에, 없으면 커밋 제목으로 새 태스크) |
| feature 브랜치 + 티켓 없음 | **브랜치명으로 티켓 자동 생성** 후 기록 (선언 의식 불필요) |
| `set_active_ticket` 지정됨 | **브랜치 무관 최우선 앵커** — main에서도 그 티켓으로 기록 |
| main/master/detached + 지정 없음 | 의도적 무티켓 지대 — `pending_commits`로 쌓고 경고. 티켓이 생기면 다음 커밋 때 pending까지 자동 회수 |

1 태스크 = 1 커밋 컨벤션. 재적용은 멱등(같은 커밋 훅 2회 = 기록 1회).

## 3. 슬래시 커맨드 (플러그인)

| 커맨드 | 역할 |
|---|---|
| `/agent-brain:setup` | 원커맨드 셋업: launcher provision(venv) + `docker compose up db` + `~/.config/agent-brain/env` 생성 + alembic + 중복 MCP 제거 + doctor 진단 |
| `/agent-brain:pipeline <braindump>` | 기획 파이프라인: ①결정 루프(질문→"해결된 고민(무엇을/왜)+미해결" 정리→`remember`, 미해결 0까지 반복, rough-{n}.md 저장) ②아키텍처+사용자 이점(합리화 금지) ③상세 기획 승인 시 **기능=티켓·스텝=태스크 자동 분해** |
| `/agent-brain:drive [ticket]` | Auto-drive: 백로그 상위부터 브랜치→태스크별 구현→검증→커밋→상태 즉시 갱신. 정지 조건: 막힘(blocked+사유)/사람 판단 필요(review)/같은 태스크 2회 실패/사용자 개입. 티켓 완료는 review에 두고 머지는 사람이 결정 |

`project-tracker` 스킬이 상시 규칙(recall 먼저, remember 기록, **git 분기는 에이전트가**)을 가이드하고, 지키지 못해도 훅이 결정적으로 잡는다.

## 4. 리포 구조

```
agent-remote-brain/
├─ .claude-plugin/          # 플러그인+마켓플레이스 매니페스트 (§0 설치 경로)
├─ .mcp.json                # 번들 MCP 서버 (launcher 경유)
├─ bin/brain-launcher.sh    # 훅·MCP 단일 진입점 (셀프-프로비저닝, fail-open)
├─ commands/                # setup.md · pipeline.md · drive.md (/agent-brain:*)
├─ skills/project-tracker/  # SKILL.md (Claude) + AGENTS-snippet.md (Codex용)
├─ hooks/
│  ├─ hooks.json            #   플러그인 전역 훅 (${CLAUDE_PLUGIN_ROOT})
│  └─ .brain/hooks/*.sh · claude/settings.json · codex/hooks.json   # 수동/Codex 템플릿
├─ src/
│  ├─ brain_core/           # 데이터 코어 (Session 인자 순수 함수 — fastapi/mcp 비의존)
│  │  ├─ models.py          #   nodes/edges/settings (kind 8종·status 5종 CHECK)
│  │  ├─ store.py           #   프로젝트/티켓/태스크 CRUD·ordering·앵커 판정
│  │  ├─ diff_ingest.py     #   커밋 diff → code/test 노드 + touches/tested_by 엣지
│  │  ├─ git.py             #   diff_of_commit/current_branch (unborn/detached 안전)
│  │  ├─ knowledge.py       #   remember/recall + delete-then-reinsert 재인덱싱
│  │  ├─ memory.py·embeddings.py  # RAG (all-MiniLM-L6-v2 로컬 ↔ 결정적 오프라인)
│  │  ├─ promotion.py       #   md 단방향 export · rules.py: 코딩/플래닝 룰 병합
│  │  ├─ workspace.py       #   cwd→프로젝트 auto-감지 (git remote/디렉토리명)
│  │  └─ migrations/        #   Alembic (v3 스키마 이관 포함, CHECK/트리거)
│  ├─ brain_cli/            # 훅 커맨드: record-commit · check-sync --engine ·
│  │                        #   snapshot · session-context · recall(-hook) ·
│  │                        #   sync-md · edit-guard
│  ├─ mcp_server/           # FastMCP 도구 17종 (얇은 어댑터 — 로직은 brain_core)
│  └─ read_api/             # 읽기 전용 FastAPI (DB-파생 ETag/304 — 교차 프로세스 안전)
├─ web/                     # 읽기 전용 뷰어 (React Flow 지도 + 칸반 + diff 상세)
├─ tests/                   # 단위(SQLite) + integration/(Postgres) + engine_equiv/
├─ docker-compose.yml       # db+api+web · 모드는 .env의 BRAIN_ENV (dev=핫리로드)
└─ docs/                    # plans(기획) · specs(스펙) · bugs(버그 로그) · braindumps
```

MCP 도구 18종: `ensure_project` `list_projects` `create_ticket` `list_tickets`
`set_ticket_status` `get_ticket` `reprioritize` `set_active_ticket` `add_task`
`set_task_status` `block_task` `unblock_task` `link_code` `link_test`
`remember` `recall` `ingest_document` `get_graph`

## 5. Codex CLI에 적용

Codex에는 플러그인 시스템이 없으므로 수동 3단계:

```bash
# 1) MCP — ~/.codex/config.toml
# [mcp_servers.agent-brain]
# command = "sh"
# args = ["/home/kay/agent-remote-brain/bin/brain-launcher.sh", "mcp"]

# 2) 훅 — 대상 레포에 템플릿 복사 (첫 실행 시 훅 신뢰(trust) 승인 필요;
#    훅은 스크립트 해시로 고정되므로 런처는 절대 두껍게 만들지 말 것)
mkdir -p <repo>/.brain && cp -r hooks/.brain/hooks <repo>/.brain/
cp hooks/codex/hooks.json <repo>/hooks.json

# 3) 워크플로우 — skills/project-tracker/AGENTS-snippet.md 내용을
#    <repo>/AGENTS.md (또는 ~/.codex/AGENTS.md 전역)에 추가.
#    "pipeline"/"drive"라고 요청하면 슬래시 커맨드와 같은 절차로 동작.
```

엔진 차이는 출력 포맷뿐(판정 로직 공유): Claude Stop=`exit 2`+stderr, Codex
Stop=force-continue JSON. 동등성은 `tests/engine_equiv/`가 보증. ⚠ Codex의
정확한 hooks.json matcher 스키마는 설치 버전 대상 capability probe로 확정 필요
(템플릿에 주석 — 미검증).

## 6. 유즈케이스

**U1 — 새 기능 (핵심 루프 — git은 전부 에이전트가)**
```
$ cd ~/my-project && claude          # 그냥 연다. 브랜치? 안 파도 됨.
[SessionStart] 프로젝트=my-project, 최근 결정 3건 주입
> 카드 입력 폼 만들자. 스키마부터.
  (에이전트가 알아서: recall → create_ticket(intent, branch=feature/card-input)
   → git switch -c feature/card-input → add_task → in_progress → 구현 → 커밋)
[PostToolUse] [brain] recorded my-project-1-s1 ← commit a1b2c3d (done)
> 오늘 여기까지.
[Stop] check-sync 통과 → 종료.  # 보드(localhost:3000)에 이미 반영돼 있음
```
직접 브랜치를 파고 작업해도 된다 — feature 브랜치에서 티켓 없이 커밋하면
**훅이 브랜치명으로 티켓을 자동 생성**해 그대로 기록한다(§2).

**U2 — 기획/결정 대화**: 코드 없이 방향만 논의해도 `remember`로 Postgres에
저장+즉시 인덱싱(+`BRAIN_WIKI_ROOT` 설정 시 Obsidian md 동시 export). 다음에
비슷한 주제를 꺼내면 recall 훅이 알아서 주입한다.

**U2b — 외부 문서 라이브러리**: "Claude Code 공식 문서 export 리포를 지식에
넣어줘" → `ingest_document(path)` — 파일 하나든 디렉토리 통째든(md/txt/rst/
html/pdf) `document` 노드로 인제스트되어 공용 `library` 프로젝트에 쌓인다.
**document 히트는 프로젝트 필터를 통과**하므로 어느 프로젝트에서 작업하든
recall/자동 주입에 참조자료가 뜬다. 파일이 바뀌면 재인제스트 = 갱신(중복 없음).

**U3 — 다음날 재개**: 새 터미널에서 `claude`만 열면 SessionStart가 활성
티켓/열린 태스크/최근 결정을 주입 — 재오리엔테이션 비용 0.

**U4 — 엔진 교차**: 오전 Claude, 오후 Codex — 같은 DB·같은 판정 로직이라
티켓/태스크/결정이 그대로 이어진다.

**U5 — 멀티 프로젝트 동시**: 두 터미널에서 다른 레포의 에이전트를 동시에 돌리면
cwd 기반 auto-감지로 각자 **별개 프로젝트**로 기록. 뷰어 셀렉터가 포트폴리오 뷰.
(같은 레포 두 워크트리 = 같은 프로젝트-다른 티켓; 이때 `set_active_ticket`은
프로젝트 전역이니 브랜치 앵커만 쓸 것. remote 없는 동명 디렉토리는 한 프로젝트로
병합되니 remote를 설정할 것.)

**U6 — 막힘/리뷰**: `block_task(사유)` → Blocked 컬럼에 사유와 함께 표시.
사람 확인이 필요하면 `review`. 승인은 게이트 없이 대화로.

**U7 — main 핫픽스**: main은 의도적 무티켓 지대 — pending 경고 →
`set_active_ticket` 후 다음 커밋 때 자동 회수(§2).

**U8 — 강제 조절**: 방해되면 `BRAIN_ENFORCE=0`(escape hatch). 더 엄격하게는
`BRAIN_STRICT=1` + edit-guard 훅(티켓 없인 편집 deny, 기본 off).

**U9 — 기획 파이프라인**: braindump → `/agent-brain:pipeline` → 결정 루프(미해결
0까지) → 아키텍처/이점 → 상세 기획 → **티켓/태스크 자동 생성**(§3).

**U10 — Auto-drive**: `/agent-brain:drive` → 백로그 자율 주행. 보드로 지켜보다
아무 때나 끼어들면 즉시 정지(§3). 정직한 한계: drive의 자율 규칙은 프롬프트-주도
(높은 준수율, 100% 아님) — 100% 보증은 훅 계층(기록·차단)이 담당한다.

## 7. 환경변수

| 변수 | 기본 | 의미 |
|---|---|---|
| `BRAIN_ENV` | dev | compose 모드: `dev`=핫리로드(api --reload+vite dev), `stg`/`prd`=스태틱 |
| `API_PORT` / `WEB_PORT` / `POSTGRES_PORT` | 8000 / 3000 / 5432 | compose 인바운드 (다른 Postgres가 5432를 쓰면 5433 등으로) |
| `DATABASE_URL` | sqlite in-memory | **단일 원본 DB — 모든 프로세스 동일 + POSTGRES_PORT와 일치 필수** |
| `BRAIN_EMBEDDINGS` | (빈값) | 빈값=오프라인 결정적(테스트) / `huggingface`=로컬 all-MiniLM-L6-v2 + PGVector (`[rag]` extra 필요) |
| `BRAIN_WIKI_ROOT` | (unset) | markdown 단방향 export 볼트 루트. unset=off |
| `BRAIN_ENFORCE` | 1 | `0` = check-sync 차단 해제 |
| `BRAIN_STRICT` | 0 | `1` = 티켓 없으면 편집 deny (edit-guard) |

## 8. 소스 개발 (플러그인 사용자는 불필요)

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev,postgres,read]"   # (+rag)
cp .env.example .env
docker compose up -d --build        # db :5432 · api :8000 · 뷰어 :3000
                                    # api가 alembic upgrade head를 대신 실행
# 테스트
.venv/bin/python -m pytest tests/                              # 단위 (SQLite, 오프라인)
docker exec agent-brain-db-1 psql -U brain -d postgres -c "CREATE DATABASE brain_test;"
BRAIN_TEST_PG_URL=postgresql+psycopg://brain:brain@localhost:5432/brain_test \
  .venv/bin/python -m pytest tests/                            # + Postgres 통합
cd web && npx tsc --noEmit && npx vitest run                   # 뷰어
```

의존성/Dockerfile 변경은 `up -d --build` 필요(소스 변경은 dev 모드 마운트로 즉시
반영). 수동(비-플러그인) 훅 설치 템플릿은 `hooks/claude/settings.json` — 플러그인과
**같이 쓰면 훅 이중 발화**하니 하나만.

## 9. 트러블슈팅

| 증상 | 원인/해법 |
|---|---|
| 커밋해도 보드에 아무것도 안 뜸 | ① `DATABASE_URL` 포트가 실제 db와 불일치(§1 우선순위 — `.env`/`~/.config/agent-brain/env`/셸 env 모두 확인) ② 레포 미등록 — `ensure_project` 먼저 ③ main에서 작업 → pending 경고(§2) |
| claude가 MCP를 인식 못함 | 플러그인 설치 여부(`claude plugin list`) 확인. 수동 등록이라면 `--scope user` 없이 add한 것 — remove 후 `--scope user`로 재등록 |
| MCP `✘ Failed to connect` | 대부분 DB 문제. connect_timeout=5라 `sh bin/brain-launcher.sh mcp`를 수동 실행하면 5초 내 에러가 보인다 |
| 훅이 아예 안 도는 느낌 | 훅/스킬은 **새 세션부터** 적용. `/hooks`로 등록 확인. 미등록 레포에선 조용히 비켜가는 게 정상(fail-open) |
| 차단당해서 답답함 | 메시지대로 add_task/커밋하거나 `BRAIN_ENFORCE=0` |
| Codex 훅이 안 돎 | 첫 실행 훅 신뢰(trust) 승인 여부, 스크립트 수정 후 재신뢰 여부 |
| recall이 비어있음 | 실 RAG는 `BRAIN_EMBEDDINGS=huggingface` + `[rag]` extra + Postgres 3종 세트 필요 (아니면 인메모리 데모 모드) |
| 포트 충돌로 db가 안 뜸 | 다른 Postgres가 5432 점유 — `.env`의 `POSTGRES_PORT`와 `DATABASE_URL`을 **같이** 바꿀 것 |

## 10. 라이선스

Private — 개인 프로젝트 (미정).
