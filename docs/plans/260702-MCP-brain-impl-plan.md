---
title: MCP Agent Brain — 상세 구현 기획안
date: 2026-07-02
status: implementation-plan
based_on:
  - docs/plans/260702-MCP-brain-plan.md
  - braindumps/260701-MCP-brain-rough-1.md
  - braindumps/260701-MCP-brain-rough-2.md
  - braindumps/260701-MCP-brain-rough-3.md
---

# MCP Agent Brain — 상세 구현 기획안

## 개요 (Executive Summary)

CLI 에이전트(Claude Code / Codex)를 실행 주체로 두고, 대화형 기획·구현·버그픽스가 자동으로 프로젝트/티켓/태스크로 추적되고 결정이 RAG로 회수되는 시스템을 실제로 빌드한다. 이 문서는 plan 문서가 남긴 "어떻게"에 해당하는 것 — 스키마 DDL과 마이그레이션, 패키지 구조와 v3 리프트/스트립 맵, MCP 도구 시그니처, 엔진 중립 `brain` CLI/훅, 읽기 전용 웹 뷰 — 를 실행 가능한 수준으로 확정한다. 빌드 순서는 Phase 0(데이터 계층 분리·스키마·store 리프트) → Phase 1(커밋→자동 기록 + 미기록 차단, Claude/Codex 동등) → Phase 2(RAG 주입 + 읽기 전용 웹 뷰) → Phase 3(md 단방향 export·우선순위/의존·멀티프로젝트)로 진행한다. 각 Phase는 뒤 Phase 없이도 독립적으로 가치를 내는 수직 슬라이스로 자른다.

## 목차 (Table of Contents)

1. [데이터 스키마 & 마이그레이션](#1-데이터-스키마--마이그레이션)
2. [패키지 구조 & Lift/Strip 맵](#2-패키지-구조--liftstrip-맵)
3. [MCP 도구 표면 (시그니처)](#3-mcp-도구-표면-시그니처)
4. [brain CLI & 훅 (엔진 중립)](#4-brain-cli--훅-엔진-중립)
5. [읽기 전용 웹 뷰 (Read-only web view)](#5-읽기-전용-웹-뷰-read-only-web-view)
6. [단계별 빌드 계획 & 테스트](#6-단계별-빌드-계획--테스트)
- [부록 A. 열린 질문/이월](#부록-a-열린-질문이월)

> **불변식(invariants):** Postgres가 단일 진실의 원본이고(md·벡터는 재생성 가능한 파생물), 기록 강제는 훅이 결정적으로 담당하며(스킬/CLAUDE.md는 의도만), markdown은 쓰기 경로에서 단방향 export되고, 모든 훅/CLI는 엔진 중립(Claude/Codex 동일 동작)이다.

---

## 1. 데이터 스키마 & 마이그레이션

> 이 절은 Plan §2.2 / §4(DB)와 NFR1·NFR2·NFR4를 구현 가능한 DDL과 Alembic 경로로 확정한다.
> 진실의 출처는 **Postgres 하나**(`nodes`/`edges` 그래프 + `content` 원문 + pgvector 임베딩). 기준 코드는 v3의 `api/app/models.py`(`Node`/`Edge`/`Setting`/`Message`), `api/app/db.py`(`Base`/`engine`/`init_db`), `api/app/graph/diff_ingest.py`(`apply_step_diff`), `api/app/services/memory.py`(`MemoryStore`), `api/app/routers/memory.py`(`_make_store`, v3 원본 `collection_name='asv3_memory'` → 신 스키마에서 `brain_memory`로 개명).

### 1. 설계 원칙 (v3 대비 변경 요지)

v3는 `Base.metadata.create_all`(=`init_db()`)만 쓰고 **Alembic이 없다**. 스키마 진화 관리를 위해 Alembic을 도입하고, v3 `nodes`/`edges`를 아래 원칙으로 이관한다.

- **질의 축은 컬럼**: `project_id`/`kind`/`status`/`ordering`. **유연 메타는 `data jsonb`**. **장문 원문은 `content text`**(TOAST 자동 처리). 이 3분할이 v3의 "모든 걸 `data` JSON에 몰아넣기"를 교정한다.
- **NFR4 (길이 제한 금지)**: v3의 `project_id String(64)`, `kind String(20)`, `status String(20)`, `label String(500)`, `edges.project_id/kind`, `settings.key String(64)`는 전부 **무제한 `text`로 변경**한다. v3에서 `Node.id`/`Edge.id/src/dst`만 무제한이었고 나머지는 `VARCHAR`였다 — 메모리 교훈(`cr:{path}` 류 id가 Postgres `VARCHAR(64)`에서 overflow, SQLite는 무시 → 테스트 통과·prod 파손)을 id뿐 아니라 **enum·라벨·key 컬럼 전체로 확장 적용**. 값이 슬러그/enum이라 안전하더라도, 프로덕션 단일 DB(Postgres)에서는 길이 제한 자체를 두지 않는다.
- **`label` → `title` 개명 + `content` 신설**: v3는 decision 원문을 `label String(500)`에 욱여넣었다(`MemoryStore.index_decision`가 `node.label`을 인덱싱, `promotion.promote_project`가 `node.label`을 md 본문으로 씀 — 500자 상한이 잠재 손실). 새 스키마는 `title`(짧은 라벨, 인덱스 대상) + `content`(무제한 원문, 임베딩 소스)로 분리한다.
- **`ordering double precision` 신설**: v3는 `ticket_order()`가 `data.order` 또는 id의 `-{n}` 접미사를 파싱해 정렬을 유도했다. 이를 **1급 컬럼**으로 승격 — 재정렬(`reprioritize`)이 값 하나만 바꾸면 되고(두 값 사이 삽입 = 중간값), gap 없는 정수 재계산이 불필요.
- **`created_at`/`updated_at timestamptz` 신설**: v3에 없던 감사/정렬 축. `updated_at`은 Postgres 트리거 + ORM `onupdate`로 자동 갱신(§8). **읽기 API의 실시간 반영(FR8)은 이 `updated_at`을 ETag 소스로 삼아 다중 프로세스(MCP·CLI·read_api)가 DB 값 하나를 공유** — 프로세스-로컬 카운터가 아님(§5와 정합).
- **transient 상태 제거**: task 라이프사이클에서 v3의 `executing`/`awaiting_review`를 `in_progress`/`review`로 치환하고 `blocked`를 추가(Plan §2.3). "executing" 소멸 → 크래시-stuck 구조적 제거.
- **id 무변경(불변식)**: 마이그레이션은 **기존 `nodes.id`를 절대 재작성하지 않는다**. `edges.src/dst`가 그 id를 참조하므로 PK 변경은 참조 파손이다. kind/status/ordering만 in-place로 갱신하고, 신규 노드에만 새 id 규약(`{project_id}:{kind}:{n}`)을 적용한다.
- **폐기 테이블**: `Message`(채널/steer 폐기, Plan §4 strip)와 LangGraph 체크포인트 테이블(`checkpoints*`; executor 폐기)은 이관하지 않는다(`0002`에서 `messages` DROP). `Setting`은 **유지**(거버넌스 Rules 절반 `get_global_rules`/`_seed_coding_rules`가 사용, project_id 없는 전역 config).

### 2. 목표 스키마 — 최종 Postgres DDL (fresh install)

신규 배포(빈 DB)는 이 DDL이 최종형이다. Alembic 최초 리비전이 이걸 생성한다.

```sql
CREATE EXTENSION IF NOT EXISTS vector;   -- db/init/01-extensions.sql (v3에서 이관)

-- ── 그래프 정점 ────────────────────────────────────────────────
CREATE TABLE nodes (
  id          text PRIMARY KEY,               -- 무제한: {project}:{kind}:{n}, cr:{path} 등 (NFR4)
  project_id  text NOT NULL,                   -- v3 String(64) → text
  kind        text NOT NULL,                   -- project|ticket|task|decision|note|code|test
  title       text,                            -- v3 label(짧은 라벨) — 인덱스 대상
  status      text,                            -- task 라이프사이클(아래) / 비-task는 대개 NULL
  ordering    double precision,                -- 백로그/칸반 정렬 (v3 ticket_order 승격)
  content     text,                            -- 장문 원문(decision/note) — 임베딩 소스, TOAST
  data        jsonb NOT NULL DEFAULT '{}',     -- 유연 메타(intent/acceptance/repo/branch/reason/pos/active_ticket)
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT nodes_kind_chk
    CHECK (kind IN ('project','ticket','task','decision','note','code','test')),
  CONSTRAINT nodes_status_chk
    CHECK (status IS NULL OR status IN ('backlog','in_progress','review','done','blocked'))
);

CREATE INDEX ix_nodes_project_kind_status ON nodes (project_id, kind, status);
CREATE INDEX ix_nodes_data_gin            ON nodes USING gin (data);
CREATE INDEX ix_nodes_content_fts         ON nodes USING gin (to_tsvector('simple', coalesce(content,'')));
CREATE INDEX ix_nodes_project_ordering    ON nodes (project_id, ordering);   -- 칸반/백로그 정렬 스캔

-- ── 그래프 간선 ────────────────────────────────────────────────
CREATE TABLE edges (
  id          text PRIMARY KEY,               -- 무제한: touch:{task}:{path}, tested_by:{task}:{path}
  project_id  text NOT NULL,                   -- v3 String(64) → text
  src         text NOT NULL,                   -- node id (무제한)
  dst         text NOT NULL,                   -- node id (무제한)
  kind        text NOT NULL,                   -- has|subdivides|touches|tested_by|decided|blocks
  CONSTRAINT edges_kind_chk
    CHECK (kind IN ('has','subdivides','touches','tested_by','decided','blocks'))
);

CREATE INDEX ix_edges_project ON edges (project_id);
CREATE INDEX ix_edges_src     ON edges (src);
CREATE INDEX ix_edges_dst     ON edges (dst);

-- ── updated_at 자동 갱신 트리거 ─────────────────────────────────
CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_nodes_updated_at BEFORE UPDATE ON nodes
  FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- ── 전역 config (v3 Setting 유지) ──────────────────────────────
CREATE TABLE settings (
  key   text PRIMARY KEY,     -- v3 String(64) → text
  value jsonb NOT NULL DEFAULT '{}'
);
```

**`kind` enum (7종)**: `project`(v3 `objective`), `ticket`, `task`(v3 `step`), `decision`, `note`(신규 — RAG 노트), `code`(v3 `code_region`), `test`. **task `status` 라이프사이클(5종)**: `backlog → in_progress → review → done` (+ `blocked`, 사유는 `data.reason`).

**티켓 상태 모델(§3와 정합)**: `nodes_status_chk`는 5-enum만 허용하며 **`active`를 의도적으로 제외**한다. 티켓의 "활성" 여부는 status 값이 아니라 **프로젝트 노드 `data.active_ticket` 포인터**로 표현한다(§3 `set_active_ticket`). 티켓 노드는 마이그레이션 remap으로 `backlog`/`done` 같은 coarse status를 보유할 수 있고(모두 CHECK 통과), 어떤 writer도 `status='active'`를 쓰면 CHECK 위반이므로 `set_ticket_status`는 enum 값만 기록해야 한다. 화면 표시 상태는 자식 task 집계로 파생(v3 `ticketDisplayStatus` 로직 유지). `decision`/`note`/`code`/`test`/`project` 노드의 `status`는 `NULL`.

**`edge.kind`**: v3의 `has|subdivides|touches|tested_by|decided|produced` 중 `produced`를 제거하고 `blocks`(Task→Task 의존, Plan §2.2)를 추가. Project→Ticket·Ticket→Task = `has`, Ticket→Task 세분 = `subdivides`, Task→Code = `touches`, Task→Test = `tested_by`, Task→Decision = `decided`. `diff_ingest.apply_step_diff`(Phase 0 리프트 후 `apply_diff`, 인자 `step_id→source_id`)가 쓰는 `touches`/`tested_by`는 그대로 유효.

### 3. pgvector 임베딩 테이블

임베딩은 **같은 Postgres**에 산다(Plan §4 "별도 DB 아님"). v3는 `langchain-postgres`의 `PGVector(collection_name='asv3_memory', use_jsonb=True, connection=DATABASE_URL)`(`_make_store`)로 관리형 2-테이블 스키마를 자동 생성한다. 이 관리형 스키마를 그대로 이관하되 collection 이름을 **`brain_memory`**로 바꾼다(§2 Phase-0 rename `asv3_memory→brain_memory`와 정합). 참조용 실제 형태:

```sql
-- langchain-postgres가 first-use에 생성/관리 (직접 CREATE 불필요, 아래는 계약 명세)
CREATE TABLE langchain_pg_collection (
  uuid      uuid PRIMARY KEY,
  name      text,        -- 'brain_memory'
  cmetadata jsonb
);

CREATE TABLE langchain_pg_embedding (
  id            varchar PRIMARY KEY,     -- 안정 청크 id: f"{node_id}:{i}"  ← upsert 키
  collection_id uuid REFERENCES langchain_pg_collection(uuid) ON DELETE CASCADE,
  embedding     vector(384),             -- all-MiniLM-L6-v2 = DeterministicEmbeddings(dim=384) 폭 고정
  document      text,                    -- 청크 원문 (RecursiveCharacterTextSplitter chunk_size=800/overlap=80)
  cmetadata     jsonb                     -- {node_id, project_id, kind, wiki_path}
);

-- 우리가 추가하는 backref 인덱스 (node 단위 재인덱싱/삭제·reconcile용) ─ Alembic post-hook
CREATE INDEX ix_embedding_node_id
  ON langchain_pg_embedding ((cmetadata ->> 'node_id'));
CREATE INDEX ix_embedding_project
  ON langchain_pg_embedding ((cmetadata ->> 'project_id'));
```

핵심 계약(전부 v3에 이미 존재, 리프트):
- **`node_id` 역참조**는 물리 FK 컬럼이 아니라 `cmetadata->>'node_id'`에 산다. `ix_embedding_node_id`(신규)가 node 단위 삭제·reconcile을 full-scan 없이 가능케 한다(v3엔 없어 full-scan이었다).
- **node 단위 재인덱싱은 반드시 delete-then-reinsert (NFR2 물리 계약)**: 안정 청크 id `f"{node_id}:{i}"`(`MemoryStore.index_text`)의 upsert만으로는 **content가 줄어 청크 수가 감소할 때** 이전의 높은 인덱스 청크(`{node_id}:{i}`, i ≥ new_count)가 삭제되지 않고 **stale/모순 recall 히트로 잔존**한다. 따라서 재인덱싱 경로(§3 `_reindex`, §4 `remember`/`record-commit`)는 `DELETE FROM langchain_pg_embedding WHERE cmetadata->>'node_id' = :id`(→ `ix_embedding_node_id`) **선행 후** `index_text` 삽입한다. "재인덱싱이 중복을 남기지 않는다"는 이 delete 선행을 전제로만 참.
- **cross-store 비원자성 → 커밋 후 재인덱싱 + reconcile**: pgvector 쓰기(`add_documents`)는 그래프 `db` 세션과 **다른 트랜잭션**이라 원자적이지 않다. 따라서 재인덱싱은 **그래프 커밋 성공 후** 수행하고(§3/§4), 실패 시 `data.reindex_pending` 마킹. 부팅/주기 **reconcile pass**가 `ix_embedding_node_id`로 (a) node 없는 dangling 벡터 삭제, (b) content 있으나 청크 0인 노드 재인덱싱을 수행해 orphan 벡터/미인덱싱을 수렴시킨다. `recall()`은 node로 해소되지 않는 히트를 드롭.
- **폭 384 고정**(`DeterministicEmbeddings(dim=384)` ↔ `all-MiniLM-L6-v2`): 임베딩 모드(오프라인 해시 vs HuggingFace)를 바꿔도 `vector(384)` 컬럼 폭이 안정. `BRAIN_EMBEDDINGS`(신 프리픽스)로 게이팅.
- **NaN 가드 유지**: `retrieve()`의 `ValueError('NaN values found')→[]` 폴백, `DeterministicEmbeddings`의 Unicode `\w+` 토크나이저(한국어/CJK all-zero 벡터→NaN 500 회피) — 스키마가 아닌 서비스 계약이지만 이 테이블과 함께 이관.
- **`content` NULL/빈 노드는 인덱싱 대상 아님**: code/test/project/ticket 노드는 `content`가 없으므로 임베딩 미생성(v3처럼 decision/note 원문만 임베딩).

`ivfflat`/`hnsw` ANN 인덱스는 초기엔 생략(레코드 수 적음, seq-scan 충분). 데이터가 커지면 별도 리비전으로 `CREATE INDEX ... USING hnsw (embedding vector_cosine_ops)` 추가 — 폭이 고정이라 안전.

### 4. v3 → 목표 스키마 컬럼 매핑

| 테이블.컬럼 (v3) | v3 타입 | 목표 | 변경 | 데이터 이관 |
|---|---|---|---|---|
| `nodes.id` | `String` (무제한) | `text` | 동일(무제한 유지) | **재작성 금지** (edges 참조) |
| `nodes.project_id` | `String(64)` | `text` | 길이 제한 제거 (NFR4) | 그대로 |
| `nodes.kind` | `String(20)` | `text` + CHECK | 제한 제거 + 값 remap | `objective→project`, `step→task`, `code_region→code`; `ticket`/`test`/`decision` 유지 |
| `nodes.label` | `String(500)` | `title text` | **개명** + 제한 제거 | 그대로 복사 (decision은 §5 특례) |
| `nodes.status` | `String(20)` | `text` + CHECK | 제한 제거 + 값 remap | `planning→backlog`, `executing→in_progress`, `awaiting_review→review`, `done→done` |
| — | — | `ordering double precision` | **신규** | `data->>'order'` → 없으면 id `-{n}` 접미사(v3 `ticket_order`) → 없으면 NULL |
| — | — | `content text` | **신규** | decision/note는 v3 `label` 원문 이관(§5); 그 외 NULL |
| `nodes.data` | `JSON` | `jsonb` + DEFAULT `'{}'` | 타입 강화 | `data::jsonb` (NULL은 `'{}'` 백필) |
| — | — | `created_at`/`updated_at timestamptz` | **신규** | `now()` 백필 (이력 없음) |
| `edges.id` | `String` (무제한) | `text` | 동일 | 그대로 |
| `edges.project_id` | `String(64)` | `text` | 제한 제거 (NFR4) | 그대로 |
| `edges.src`/`dst` | `String` (무제한) | `text` | 동일 | 그대로 |
| `edges.kind` | `String(20)` | `text` + CHECK | 제한 제거 + `produced→` 폐기 | `produced` 간선 삭제(리뷰) 또는 `has`로 접기 |
| `settings.key` | `String(64)` | `text` | 제한 제거 | 그대로 |
| `settings.value` | `JSON` | `jsonb` | 타입 강화 | `value::jsonb` |
| `messages.*` | — | **DROP** | 채널 폐기 | 이관 안 함 |

### 5. `label→content` 특례 (지식 노드)

v3 `decision` 노드는 원문이 `label String(500)`에 있다(`index_decision`/`promote_project`가 `node.label` 사용). 이관 SQL:

```sql
-- decision/note: 원문을 content로, title은 짧은 파생 라벨로
UPDATE nodes
   SET content = title,                               -- 직전 단계에서 label→title 복사됨
       title   = left(regexp_replace(title, '\s+', ' ', 'g'), 120)
 WHERE kind IN ('decision','note');
```

이관 직후 **1회성 재인덱싱**을 돌려 pgvector를 `content` 기준으로 재생성한다(`MemoryStore.index_text(content, {node_id, project_id, kind})` per node, node별 **delete-then-reinsert** — §3 계약). 안정 청크 id라 재실행이 idempotent. 이후엔 `remember`/커밋 훅의 쓰기 경로가 NFR2를 지킨다.

### 6. Alembic 마이그레이션 경로

v3에 Alembic이 없으므로 **도입 + 베이스라인 스탬프 + 진화** 3-리비전 체계.

```
alembic/
  env.py                      # target_metadata = app.db.Base.metadata; DATABASE_URL 주입
  versions/
    0001_baseline_v3.py       # v3 현행 스키마(create_all과 동일)를 명시적 DDL로 — 기존 DB는 stamp만
    0002_brain_schema.py      # 본 이관 (아래)
    0003_embedding_indexes.py # ix_embedding_node_id / ix_embedding_project (langchain 테이블 존재 후)
```

**`0002_brain_schema.py` 업그레이드 순서** (Postgres. `op.execute` 원시 SQL 위주 — CHECK/USING 캐스팅/데이터 remap 때문):

```python
def upgrade():
    # (1) 길이 제한 제거 (NFR4) — VARCHAR → text, JSON → jsonb
    op.execute("ALTER TABLE nodes ALTER COLUMN project_id TYPE text")
    op.execute("ALTER TABLE nodes ALTER COLUMN kind       TYPE text")
    op.execute("ALTER TABLE nodes ALTER COLUMN status     TYPE text")
    op.execute("ALTER TABLE nodes ALTER COLUMN data       TYPE jsonb USING data::jsonb")
    op.execute("ALTER TABLE nodes ALTER COLUMN data       SET DEFAULT '{}'::jsonb")
    op.execute("UPDATE nodes SET data='{}'::jsonb WHERE data IS NULL")   # SET NOT NULL 전 백필 (raw-SQL/구경로 NULL 방어)
    op.execute("ALTER TABLE nodes ALTER COLUMN data       SET NOT NULL")
    op.execute("ALTER TABLE edges ALTER COLUMN project_id TYPE text")
    op.execute("ALTER TABLE edges ALTER COLUMN kind       TYPE text")
    op.execute("ALTER TABLE settings ALTER COLUMN key     TYPE text")     # NFR4 — §1.4 매핑과 정합
    op.execute("ALTER TABLE settings ALTER COLUMN value   TYPE jsonb USING value::jsonb")

    # (2) label → title 개명, 신규 컬럼
    op.alter_column("nodes", "label", new_column_name="title", type_=sa.Text())
    op.add_column("nodes", sa.Column("ordering", sa.Float()))        # double precision
    op.add_column("nodes", sa.Column("content", sa.Text()))
    op.add_column("nodes", sa.Column("created_at", sa.DateTime(timezone=True),
                                     server_default=sa.text("now()"), nullable=False))
    op.add_column("nodes", sa.Column("updated_at", sa.DateTime(timezone=True),
                                     server_default=sa.text("now()"), nullable=False))

    # (3) 값 remap (kind / status) — CHECK 걸기 전에
    op.execute("UPDATE nodes SET kind='project' WHERE kind='objective'")
    op.execute("UPDATE nodes SET kind='task'    WHERE kind='step'")
    op.execute("UPDATE nodes SET kind='code'    WHERE kind='code_region'")
    op.execute("UPDATE nodes SET status=CASE status "
               "WHEN 'planning' THEN 'backlog' WHEN 'executing' THEN 'in_progress' "
               "WHEN 'awaiting_review' THEN 'review' ELSE status END")

    # (4) ordering 백필 (data.order → id 접미사 -{n})
    op.execute("UPDATE nodes SET ordering = (data->>'order')::float "
               "WHERE data ? 'order' AND (data->>'order') ~ '^-?[0-9.]+$'")
    op.execute(r"UPDATE nodes SET ordering = "
               r"substring(id from '-([0-9]+)$')::float "
               r"WHERE ordering IS NULL AND id ~ '-[0-9]+$'")

    # (5) 지식 노드 label→content (§5)
    op.execute("UPDATE nodes SET content=title, "
               "title=left(regexp_replace(title,'\\s+',' ','g'),120) "
               "WHERE kind IN ('decision','note')")

    # (6) produced 간선 정리
    op.execute("DELETE FROM edges WHERE kind='produced'")

    # (7) CHECK 제약 + 신규 인덱스
    op.execute("ALTER TABLE nodes ADD CONSTRAINT nodes_kind_chk "
               "CHECK (kind IN ('project','ticket','task','decision','note','code','test'))")
    op.execute("ALTER TABLE nodes ADD CONSTRAINT nodes_status_chk "
               "CHECK (status IS NULL OR status IN "
               "('backlog','in_progress','review','done','blocked'))")
    op.execute("ALTER TABLE edges ADD CONSTRAINT edges_kind_chk "
               "CHECK (kind IN ('has','subdivides','touches','tested_by','decided','blocks'))")
    op.create_index("ix_nodes_project_kind_status", "nodes", ["project_id","kind","status"])
    op.create_index("ix_nodes_data_gin", "nodes", ["data"], postgresql_using="gin")
    op.execute("CREATE INDEX ix_nodes_content_fts ON nodes "
               "USING gin (to_tsvector('simple', coalesce(content,'')))")
    op.create_index("ix_nodes_project_ordering", "nodes", ["project_id","ordering"])

    # (8) updated_at 트리거
    op.execute("CREATE OR REPLACE FUNCTION touch_updated_at() RETURNS trigger AS $$ "
               "BEGIN NEW.updated_at:=now(); RETURN NEW; END; $$ LANGUAGE plpgsql")
    op.execute("CREATE TRIGGER trg_nodes_updated_at BEFORE UPDATE ON nodes "
               "FOR EACH ROW EXECUTE FUNCTION touch_updated_at()")

    # (9) messages 폐기
    op.drop_table("messages")
```

**주의 — SQLite 비대칭**: v3 테스트는 in-memory SQLite(`db.py`)를 쓰고 SQLite는 `ALTER COLUMN ... TYPE`/`USING`/일부 CHECK를 지원하지 않는다. 이관 리비전은 **Postgres 전용 경로**로 작성하고(`op.execute` 원시 SQL), SQLite 테스트는 Alembic을 돌리지 않고 목표 `Base.metadata.create_all`로 직접 생성한다. **단 CHECK 제약은 ORM(`__table_args__`, §8)에도 선언**해 `create_all`이 SQLite에도 동일 제약을 재현하게 한다 — 그렇지 않으면 `INVALID_KIND`/`INVALID_STATUS` 거부가 SQLite에서 no-op으로 green pass(메모리 교훈: SQLite가 위반을 삼켜 prod만 파손). 마이그레이션 검증 자체는 **실제 Postgres 컨테이너**(`pgvector/pgvector:pg16`, `docker-compose.db.yml`)에서만 CI로 돌린다.

### 7. 데이터-보존 마이그레이션 체크리스트

1. **백업 먼저**: `pg_dump -Fc controltower > pre_brain.dump` (NFR7 이식성 원본). 롤백은 dump 복원.
2. **베이스라인 스탬프**: 기존 prod DB에 `alembic stamp 0001_baseline_v3` (create_all로 만들어진 현행을 0001과 동일 취급, 재-DDL 없음).
3. **드라이런**: dump를 staging DB에 복원 후 `alembic upgrade head` 전체 수행. 아래 불변식 검증.
4. **id 불변 검증**: 이관 전후 `SELECT count(*) FROM nodes`, `SELECT count(*) FROM edges` 동일. `nodes.id` **집합**이 pre=post로 byte-identical(카운트뿐 아니라 집합 비교). `edges`의 모든 `src`/`dst`가 `nodes.id`에 존재(고아 간선 0): `SELECT count(*) FROM edges e LEFT JOIN nodes n ON e.src=n.id WHERE n.id IS NULL` = 0 (dst 동일).
5. **kind/status 소진 검증**: `SELECT DISTINCT kind FROM nodes` ⊆ 7-enum, `SELECT DISTINCT status FROM nodes WHERE status IS NOT NULL` ⊆ 5-enum. 남은 `objective`/`step`/`code_region`/`planning`/`executing`/`awaiting_review`가 0. `produced` 간선 0.
6. **content 이관 검증**: `SELECT count(*) FROM nodes WHERE kind IN ('decision','note') AND content IS NULL` = 0. **잠재 truncation 사전 탐침**(손실을 단정하지 말 것): 이관 전 `SELECT id FROM nodes WHERE kind IN ('decision','note') AND length(label)=500` — v3 `label` 500자 상한에 걸렸던 행은 쓰기 시 이미 잘렸을 수 있으므로(복구 불가) 히트는 **검토 대상으로 플래그**, dump에서 원문 확인.
7. **ordering 백필 스팟체크**: 프로젝트별 ticket `ORDER BY ordering`이 v3 `orderedTickets`(id 접미사 순)와 일치.
8. **jsonb 무결성**: `data::jsonb` 캐스팅 실패 행 없음(사전에 `SELECT id FROM nodes WHERE NOT (data::text ~ '^\s*[\{\[]')`로 스캔 — v3 JSON이라 사실상 안전).
9. **pgvector 1회성 재인덱싱**: `content` 기준으로 decision/note 전량 `index_text`(node별 delete-then-reinsert) 재실행. 검증 분모는 **content 보유 지식 노드 수**: `SELECT count(*) FROM nodes WHERE kind IN ('decision','note') AND content IS NOT NULL AND content <> ''` = N일 때 청크 수 ≥ N(노드당 최소 1청크). **총 노드 수와 비교 금지**(code/test/project/ticket은 임베딩 없음). 추가로 dangling 0 확인: `SELECT count(*) FROM langchain_pg_embedding e WHERE NOT EXISTS (SELECT 1 FROM nodes n WHERE n.id = e.cmetadata->>'node_id')` = 0.
10. **인덱스/트리거 존재 확인**: `ix_nodes_project_kind_status`/`ix_nodes_data_gin`/`ix_nodes_content_fts`/`ix_nodes_project_ordering`/`ix_embedding_node_id`/`ix_embedding_project`, `trg_nodes_updated_at` 생성됨.
11. **앱 스모크**: 목표 `models.py`(개정된 `Node`)로 부팅 → `get_graph`(v3 `store.get_graph` 리프트)가 프로젝트 그래프를 200으로 직렬화, `recall`이 이관된 decision을 반환.
12. **되돌리기 경로**: `downgrade()`는 title→label 개명 복원 + 신규 컬럼 drop만 제공(값 remap은 손실적). **데이터 왕복 무손실은 목표가 아님** — 정식 롤백은 dump 복원(item 1). Phase 0의 'round-trip lossless' 성공 기준은 **빈 DB 스키마 한정**으로 읽는다: 데이터 없는 DB에서 `upgrade→downgrade→upgrade` 후 스키마가 동일(autogenerate diff 공집합).
13. **data NULL 사전 정리**: 이관 전 `SELECT count(*) FROM nodes WHERE data IS NULL` 확인 — step (1)이 `'{}'` 백필하나, 사전 카운트로 예상 밖 대량 NULL을 감지(경로 버그 신호).
14. **자동화(수동 런북 아님)**: 위 4·5·6·9·10 불변식은 §6 Phase 0의 **Postgres 통합 테스트**로 코드화 — `0001` 베이스라인에 legacy 행(`objective`/`step`/`code_region`, `planning`/`executing`/`awaiting_review`, `produced` 간선, 64자 초과 `cr:{deep/long/path}` id, `data=NULL` 행)을 시드 → `upgrade head` → DISTINCT kind⊆7 / status⊆5 / 고아·dangling=0 / `nodes.id` 집합 pre=post / `produced` 소멸을 assert. 추가로 migrated 스키마 == `Base.metadata`(autogenerate 공집합, 단 plpgsql 트리거·FTS 표현식 인덱스는 ORM 밖이라 비교 제외).

### 8. ORM 반영 (`api/app/models.py`)

목표 `Node`는 v3 대비: `project_id/kind/status`를 `mapped_column(Text)`로, `label`→`title: Mapped[str] = mapped_column(Text)`, 신규 `ordering: Mapped[float|None] = mapped_column(Float)`, `content: Mapped[str|None] = mapped_column(Text)`, `data: Mapped[dict] = mapped_column(JSONB, default=dict)`, `created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())`, `updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())`. `Edge`는 `project_id/kind`를 `Text`로. Postgres 전용이 확정이므로 `sqlalchemy.dialects.postgresql.JSONB`를 직접 임포트(v3의 dialect-중립 `JSON` 대신). `store.py` 리프트 시 `add_ticket`/`create_project`의 `status='planning'`은 `'backlog'`으로, `label=` 인자는 `title=`로 갱신.

- **CHECK를 ORM에 선언**: `nodes_kind_chk`/`nodes_status_chk`/`edges_kind_chk`를 `__table_args__`의 `sa.CheckConstraint`로 선언 — `create_all`이 **SQLite에도 동일 제약을 재현**해 fast 유닛 티어에서 `INVALID_KIND`/`INVALID_STATUS`(그리고 `kind='bogus'`/`status='active'`/`edge kind='produced'`) 거부가 실제로 걸린다. Alembic op.execute DDL(§6 step 7)은 동일 제약의 **마이그레이션 미러**. 두 백엔드 공통 유닛 + Postgres 통합 잡에서 파라미터라이즈로 `TICKET_STATUS`/`TASK_STATUS`의 모든 쓰기 값이 `nodes_status_chk`를 만족하는지 검증(§3의 out-of-CHECK 값이 SQLite green으로 위장 불가).
- **updated_at 이중화**: plpgsql `trg_nodes_updated_at`는 Postgres 전용이라 SQLite create_all엔 없다. `onupdate=func.now()`를 병행해 SQLite fast 티어에서도 갱신 의미를 유지(트리거 == 정식, `onupdate` == 유닛 미러). `updated_at` 전진 여부의 정밀 검증은 **Postgres-pinned 통합 테스트**로만 assert(SQLite 유닛 티어에서는 단정 금지). `trg_nodes_updated_at`/FTS 표현식 인덱스는 `Base.metadata`에 없으므로 autogenerate 동등 비교(§7.14)에서 제외.

---

## 2. 패키지 구조 & Lift/Strip 맵

> 목표: agent-system-v3의 **데이터/RAG/diff 척추만** 뽑아 FastAPI-독립 `brain_core` 패키지로 세우고, 그 위에 MCP 서버·`brain` CLI·훅·읽기 전용 웹을 얹는다. executor/lifecycle/steer/거버넌스-라우팅은 삭제한다. 아래는 **개발자가 그대로 파일을 옮기며 만드는** 레이아웃과 파일별 이관표다. 전 구간 정규명: env prefix `BRAIN_`(`BRAIN_EMBEDDINGS`/`BRAIN_WIKI_ROOT`)·DB `DATABASE_URL`·pgvector collection `brain_memory`·SessionStart CLI `brain session-context`·diff 함수 `apply_diff(source_id=…)`.

### 레포 패키지 레이아웃

```
agent-remote-brain/
├─ brain_core/                 # ① FastAPI 독립 데이터 코어 (MCP·CLI·read-api 공용)
│  ├─ __init__.py
│  ├─ config.py                # NEW: env 로딩(BRAIN_* prefix) + DATABASE_URL(단일 정본, 별칭 없음)
│  ├─ db.py                    # LIFT: v3 db.py (Base/engine/SessionLocal/init_db/get_session), checkpointer 제거
│  ├─ models.py                # LIFT(수정): Node/Edge/Setting (라이프사이클 컬럼 진화 + CheckConstraint를 ORM에 선언)
│  ├─ ids.py                   # LIFT: slugify, unique_slug, ticket/task id 생성
│  ├─ store.py                 # LIFT(수정): nodes/edges CRUD·ordering·neighbors·get_graph (executor fn strip)
│  ├─ diff_ingest.py           # LIFT: parse_diff/apply_diff (step_id→source_id 일반화)
│  ├─ git.py                   # LIFT: repo.py의 diff_since/head_sha/diff_of_commit/commit_all
│  ├─ embeddings.py            # LIFT(verbatim): make_embeddings/DeterministicEmbeddings
│  ├─ memory.py                # LIFT(수정): MemoryStore + PGVector(collection=brain_memory) 와이어링 (Node 결합 제거)
│  ├─ promotion.py             # LIFT(수정): md on-write export (Node 질의 제거), BRAIN_WIKI_ROOT
│  ├─ rules.py                 # LIFT: governance.py의 Rules 절반만
│  └─ migrations/              # NEW: Alembic (nodes/edges DDL, pgvector 확장, CHECK/trigger)
├─ mcp_server/                 # ② FastMCP 앱 — 에이전트가 붙는 도구 표면 (정본 패키지명)
│  ├─ server.py                # NEW: FastMCP 인스턴스 + brain_core 직접 호출 (from brain_core.db/... import)
│  └─ tools.py                 # NEW: ensure_project/create_ticket/add_task/remember/recall… (17개)
├─ brain_cli/                  # ③ 훅이 호출하는 결정적 CLI (Typer, 얇은 런처) (정본 패키지명)
│  └─ main.py                  # NEW: record-commit / check-sync --engine / recall / session-context / sync-md
├─ hooks/                      # ④ 엔진-중립 훅 템플릿 (설치 시 대상 레포로 복사; 로직은 brain_cli에)
│  ├─ .brain/hooks/            #   → 대상 레포 .brain/hooks/*.sh 얇은 런처(§4 정본 경로)
│  │  ├─ session-context.sh    #     SessionStart      → brain session-context
│  │  ├─ recall.sh             #     UserPromptSubmit  → brain recall
│  │  ├─ record-commit.sh      #     PostToolUse(Bash git commit) → brain record-commit
│  │  ├─ check-sync-claude.sh  #     Stop              → brain check-sync --engine claude
│  │  ├─ check-sync-codex.sh   #     Stop              → brain check-sync --engine codex
│  │  └─ edit-guard.sh         #     PreToolUse(Edit/Write | apply_patch) 편집 가드(strict, 기본 off)
│  ├─ claude/settings.json     #   → 대상 레포 .claude/settings.json 등록 템플릿
│  └─ codex/hooks.json         #   → 대상 레포 루트 hooks.json 등록 템플릿(apply_patch/force-continue 어댑팅)
├─ read_api/                   # ⑤ 웹 뷰 급전용 얇은 read-only FastAPI (선택)
│  ├─ main.py                  # NEW: get_graph/step_detail GET + ETag(=max(updated_at)/count per project)
│  └─ revision.py              # NEW: ETag = max(nodes.updated_at)/count per project_id DB 질의(교차 프로세스 안전)
├─ web/                        # ⑥ read-only React 뷰어 (v3 프론트 리프트)
│  └─ src/…                    # LIFT(수정): 읽기 표면만, MockApiClient·쓰기·messages 폐기
├─ skills/project-tracker/     # NEW: Claude 스킬 + AGENTS.md (Codex)
├─ docker-compose.yml          # LIFT(수정): db(pgvector)+web(+read_api), host-api 분리 폐기
└─ db/init/01-extensions.sql   # LIFT: CREATE EXTENSION vector
```

핵심 경계: **`brain_core`는 `fastapi`/`langgraph`/`mcp`를 import하지 않는다.** SQLAlchemy Session을 인자로 받는 순수 함수/모델만 노출하고, `mcp_server`·`brain_cli`·`read_api` 세 소비자가 이를 공유한다. 세 소비자는 **동일 `DATABASE_URL`과 동일 collection `brain_memory`** 로 부팅 시 해석되어야 한다(NFR1; bootstrap에서 assert). `mcp`는 v3에 없던 **완전 신규** 의존성이다. 훅 등록 파일은 대상 레포 루트의 `.claude/settings.json`(Claude)과 `hooks.json`(Codex)이며, 런처는 `.brain/hooks/*.sh`다(§4와 일치).

### Phase 0 — 데이터 코어를 FastAPI에서 떼어내기

Phase 1(커밋→자동기록) 착수 전, 아래를 먼저 끝낸다. 이것이 나머지 전체의 기반이다.

1. **패키지 이식:** v3 `api/app/{db,models}.py`, `graph/{store,diff_ingest}.py`, `git/repo.py`, `services/{memory,embeddings,promotion}.py`를 `brain_core/`로 복사. import 경로를 `app.` → `brain_core.`로 치환(잔존 `app.` import 0건 확인 — mcp_server/brain_cli bootstrap 포함).
2. **FastAPI 결합 절단:** `store.py`/`memory.py`/`promotion.py`는 이미 `Session`을 **명시 인자**로 받으므로(전역 세션 없음) 그대로 동작한다. `db.py`에서 `make_checkpointer`/`_PG_CONN`/`_CHECKPOINTER`(LangGraph)만 삭제 — `langgraph-checkpoint-postgres` 의존성이 여기서 빠진다.
3. **모델 진화 + 마이그레이션:** `Node.label`→`title`, `+ordering(double precision)`, `+content(text)`, `+created_at/updated_at`. **`Node.id`/`Edge.id`/`src`/`dst`/`Setting.key`는 무제한 `text` 유지**(v3 VARCHAR(64) 오버플로 교훈, NFR4). kind/status/edge-kind CHECK는 **ORM `__table_args__`에도 선언**해 SQLite `create_all`이 Postgres와 동일 제약을 재현하게 한다(SQLite-통과/Postgres-실패 방지). 마이그레이션 검증은 **Postgres에서** 돌린다.
4. **RAG 재추상화:** `memory.index_decision`/`promotion.promote_project`의 `Node`(kind=='decision') 결합을 제거하고, model-agnostic `index_record(text, metadata)` / `promote_node(node_row)`로 일반화. `index_text`/`retrieve`/`context_packet` 아래 텍스트 API는 손대지 않는다. env prefix `ASV3_` → `BRAIN_` 리네임(`BRAIN_EMBEDDINGS`, `BRAIN_WIKI_ROOT`), pgvector collection `asv3_memory` → `brain_memory`. 노드 재인덱싱은 **delete-by-node then reinsert**(`cmetadata->>'node_id'` 삭제 후 `index_text`)로 계약(NFR2; 축소 콘텐츠의 stale 트레일링 chunk 방지).
5. **스모크 테스트:** FastAPI/uvicorn 없이 `python -c "from brain_core import store, memory"` + 인메모리 SQLite로 `create_project`/`index_text`/`apply_diff` 왕복이 도는지 확인. (v3 비동기 테스트 flakiness는 executor와 함께 사라짐 — 데이터 코어 테스트는 동기.)

> 성공 기준: `brain_core`가 `fastapi`·`langgraph`·`mcp` 없이 import·CRUD·인덱싱·diff 인제스트를 수행. 이 시점에서 MCP 서버와 `brain` CLI는 순수 소비자로 얹기만 하면 된다.

### 파일별 이관표 — graph-data-layer

| v3 파일 / 심볼 | 액션 | 새 경로 | 이유 |
|---|---|---|---|
| `models.py` :: `Node`, `Edge` | LIFT(수정) | `brain_core/models.py` | 코어 그래프 스키마. `label→title`,`+ordering/content/타임스탬프`; id/src/dst 무제한 text 유지; kind/status/edge-kind CheckConstraint를 `__table_args__`에 선언 |
| `models.py` :: `Setting` | LIFT | `brain_core/models.py` | 범용 전역 config 저장소(non-project). `key`도 무제한 text |
| `models.py` :: `Message` | STRIP | — | §1에서 `messages` 테이블 DROP(0002). 채널 폐기 → `/messages` 엔드포인트·`getMessages`·`ChannelMessage`·`loadMessages` 전부 제거. 웹 실시간 반영은 `/graph` ETag 폴링으로 대체 |
| `store.py` :: `create_project`,`add_ticket`,`ticket_order`,`next_ticket_id`,`seed_graph`,`list_projects`,`set_project_meta`,`delete_project`,`get_graph`,`neighbors`,`owning_path`,`save_layout`,`step_detail` | LIFT(수정) | `brain_core/store.py` | 순수 CRUD·ordering·traversal·직렬화. v3 `planning` 상태 가정만 `backlog`로 치환 |
| `store.py` :: `unique_slug` | LIFT | `brain_core/ids.py` | 충돌 안전 slug 생성 |
| `store.py` :: `reconcile_stale_execution` | STRIP | — | LangGraph 워커 크래시 복구; transient `executing` 상태 제거로 구조적 불필요 |
| `store.py` :: `next_step`,`review_step`+`_REVIEW_NEXT`,`approve_plan`,`_replace_step_children`,`_ensure_ticket_under_objective` | STRIP | — | executor 루프·리뷰 게이트·plan 승인 = 라이프사이클 상태기계 |
| `graph/revision.py` | STRIP→NEW | `read_api/revision.py` | v3 in-process `after_flush/after_commit` 카운터는 다중 프로세스(MCP·CLI 외부 쓰기)에서 read_api ETag를 무효화 못 함(304 고착) → **ETag = max(nodes.updated_at)/count per project_id DB 질의**로 재구현. 모든 라이터가 공유하는 Postgres 값 사용 |

### 파일별 이관표 — rag-layer

| v3 파일 / 심볼 | 액션 | 새 경로 | 이유 |
|---|---|---|---|
| `services/embeddings.py` :: `make_embeddings`,`DeterministicEmbeddings` | LIFT(verbatim) | `brain_core/embeddings.py` | 384d 오프라인/HF 선택 시밈. Korean `\w` NaN 픽스 보존(NFR5). env `BRAIN_EMBEDDINGS` |
| `services/memory.py` :: `MemoryStore`,`index_text`,`retrieve`,`context_packet` | LIFT(verbatim) | `brain_core/memory.py` | model-agnostic RAG 코어. NaN-guard 보존 |
| `services/memory.py` :: `index_decision` | LIFT(수정) | `brain_core/memory.py::index_record` | Node ORM 결합 제거 → 범용 `(text, metadata)` |
| `routers/memory.py` :: `_make_store`,`_build_memory`,`_LazyMemory`,`MEMORY` | LIFT(수정) | `brain_core/memory.py` | PGVector vs InMemory 지연 싱글턴 와이어링; collection `brain_memory`(정본) |
| `routers/memory.py` :: GET `/memory/search`, POST `/memory/reindex/{pid}` | STRIP→NEW | `mcp_server/tools.py::recall` | HTTP 검색 라우트만 MCP `recall`로 재노출. **재인덱싱은 쓰기 시 암묵 수행**(remember/record-commit이 delete-by-node then `index_text`; NFR2) — 별도 `reindex` 도구 없음 |
| `services/promotion.py` :: `promote_project`,`_wiki_dir` | LIFT(수정) | `brain_core/promotion.py` | md write+index 패턴 리프트; `Node`(decision) 질의 제거. env `BRAIN_WIKI_ROOT`(정본, `ASV3_LLM_WIKI_ROOT`/`BRAIN_MD_ROOT` 별칭 폐기) |

### 파일별 이관표 — diff-git-layer

| v3 파일 / 심볼 | 액션 | 새 경로 | 이유 |
|---|---|---|---|
| `graph/diff_ingest.py` :: `parse_diff`,`TouchedFile`,`_is_test_path`,`_TEST_RE` | LIFT(verbatim) | `brain_core/diff_ingest.py` | unidiff 파싱·test/code 분류. 순수, 결합 없음 |
| `graph/diff_ingest.py` :: `apply_step_diff` | LIFT(수정) | `brain_core/diff_ingest.py::apply_diff` | 멱등 code/test 노드+touches/tested_by 엣지 upsert. `step_id`→범용 `source_id`(edge src). 소비자는 `apply_diff(source_id=…)`로 호출 |
| `git/repo.py` :: `diff_since`,`head_sha`,`diff_of_commit`,`EMPTY_TREE`,`_git` | LIFT(verbatim) | `brain_core/git.py` | PostToolUse(commit) 훅의 diff 캡처 알맹이. record-commit은 `diff_of_commit`(HEAD^ 대비)을 정경로로 사용 |
| `git/repo.py` :: `commit_all` | LIFT(선택) | `brain_core/git.py` | 훅은 커밋 뒤에 뜨므로 커밋 저작 불필요; 브랜치=티켓 seed init에만 존치 |

### 파일별 이관표 — strip-surface (executor/lifecycle)

| v3 파일 / 심볼 | 액션 | 새 경로 | 이유 |
|---|---|---|---|
| `services/executor.py` (전체) | STRIP | — | claude/codex subprocess 실행. 이제 에이전트 CLI가 곧 executor |
| `services/lifecycle_graph.py` (전체) | STRIP | — | LangGraph StateGraph/interrupt/resume/autonomy throttle. MCP host가 턴 소유 |
| `routers/lifecycle.py` :: `_EXEC_LOCKS`,`_invoke_async`,`start_plan`,`approve_plan`,`review_step`,`resume_step_review`,`_finalize_*` | STRIP | — | exec-lock·async 워커·리뷰 게이트 = 폐기 대상 오케스트레이션 |
| `routers/lifecycle.py` :: `_ingest_step_diff`,`_upsert_step_decision` | LIFT(수정) | `brain_cli/main.py::record-commit` | diff→그래프+RAG 브리지. `apply_diff(source_id=…)` 호출로 재작성; StateGraph 콜백 결합 제거 |
| `routers/lifecycle.py` :: `_ensure_git_repo`,`_resolve_repo_path`,`_remove_repo_dir`,`_repo_dir` | LIFT | `brain_core/git.py` | per-project 레포 관리(guarded rmtree). 워크스페이스 유지 시 그대로 |
| `services/intent.py` (전체) | STRIP | — | NL→op 분류기. 에이전트가 자연어 직접 해석 |
| `routers/steer.py` (전체) | STRIP | — | steer 디스패치. CLI 대화가 채널을 대체 |
| `services/governance.py` :: model-routing(`POINTS`,`resolve_engine`,`make_*`)+autonomy dial | STRIP | — | per-point transport/모델 라우팅·자율 다이얼 = 단일 고정 브레인이라 불필요 |
| `services/governance.py` :: `get_global_rules`,`_seed_coding_rules`,`resolve_rules`,`_merge_rule`,`MAX_RULES_CHARS` | LIFT | `brain_core/rules.py` | 코딩/플래닝 규칙 병합(모델-라우팅과 독립) = config 계층 |
| `services/planner.py` :: Planner/ProjectPlanner 계층 전체 | STRIP | — | 티켓→StepSpec 분해. host가 인라인 수행 |
| `services/planner.py` :: `slugify`,`with_planning_rules` | LIFT | `brain_core/ids.py` | 순수 문자열 헬퍼(Korean-safe slug) |
| `services/prompt_build.py` :: `build_step_prompt` 등 | STRIP | — | CliExecutor용 프롬프트 조립. 에이전트=executor라 소멸 (RAG 주입은 `context_packet`가 담당) |
| `services/llm.py` (전체) | STRIP | — | multi-transport LLM 팩토리. MCP-only면 직접 completion 없음 |
| `schemas_plan.py` :: `StepSpec`,`PlanProposal`,`ProjectProposal` | STRIP | — | 플래닝 라이프사이클 DTO |
| `services/{assistant,channel,message_gen}.py`, `routers/channel.py` | STRIP | — | 채널/메시지 생성 = CLI 대화로 대체 (messages 테이블 DROP과 정합) |

### 파일별 이관표 — config-infra & routers

| v3 파일 / 심볼 | 액션 | 새 경로 | 이유 |
|---|---|---|---|
| `db.py` :: `Base`,`engine`,`SessionLocal`,`init_db`,`get_session`,`_make_engine` | LIFT(수정) | `brain_core/db.py` | SQLAlchemy 2.0 셋업. StaticPool 테스트 경로 유지. URL은 `DATABASE_URL` 단일 정본 |
| `db.py` :: `make_checkpointer`,`_PG_CONN`,`_CHECKPOINTER` | STRIP | — | LangGraph 체크포인터 = executor 상태 전용 |
| `db.py` :: `_libpq_url` | LIFT(선택) | `brain_core/db.py` | SQLAlchemy→libpq URI 변환 소형 헬퍼 |
| `main.py` (FastAPI app + lifespan reconcile) | STRIP→NEW | `read_api/main.py` | 7-라우터 앱·크래시 복구 폐기 → graph+memory read 전용 얇은 앱 신규 |
| `routers/graph.py` | LIFT(수정) | `read_api/main.py` + `mcp_server/tools.py::get_graph` | 읽기 그래프 엔드포인트(ETag=max(updated_at)) |
| `routers/projects.py` (프로젝트 CRUD) | STRIP→NEW | `mcp_server/tools.py` | 로직은 `store`에; CRUD를 `ensure_project`/`list_projects` MCP 도구로 |
| `routers/governance.py`, `routers/memory.py`(라우트부) | STRIP | — | 라우트는 폐기, 로직만 리프트됨(위) |
| `schemas.py` (Pydantic DTO) | LIFT(수정) | `mcp_server/tools.py` + `read_api/` | MCP 도구 반환/웹 read DTO 부분집합만 |
| `main.py` :: `_CatchAllMiddleware`(CORS 안쪽) | LIFT | `read_api/main.py` | 500에도 CORS 헤더 유지, ETag expose |
| `docker-compose.hostapi.yml` | STRIP | — | host-api 분리 = claude-CLI executor 전용. 불필요 |
| `docker-compose.yml`, `docker-compose.db.yml` | LIFT(수정) | `docker-compose.yml` | db(pgvector:pg16)+web(+read_api) 단순 구성. MCP/훅은 호스트 |
| `db/init/01-extensions.sql` | LIFT | `db/init/01-extensions.sql` | `CREATE EXTENSION vector` |

### 파일별 이관표 — web-frontend (읽기 전용 뷰어)

| v3 파일 / 심볼 | 액션 | 새 경로 | 이유 |
|---|---|---|---|
| `api/ApiClient.ts` | LIFT(수정) | `web/src/api/ApiClient.ts` | READ 절반만(`getGraph`/`getStepDetail`/`owningPath`/`listProjects`/`subscribe`); `getMessages`·write 메서드 삭제 |
| `domain/graph.ts` (model+selectors) | LIFT(수정) | `web/src/domain/graph.ts` | 그래프 모델·순수 셀렉터. `NodeKind`/`EdgeKind`/`Status` 어휘를 새 스키마로 갱신(project\|ticket\|task\|decision\|note\|code\|test / has\|subdivides\|touches\|tested_by\|decided\|blocks / backlog\|in_progress\|review\|done\|blocked) |
| `api/dto.ts` :: `StepDetail`,`DiffBlob`,`Acceptance` | LIFT(수정) | `web/src/api/dto.ts` | read DTO 유지; `ChannelMessage`(messages DROP) 및 write DTO(`SteerResult`/`ReviewAction`/`PlanProposal`) 삭제 |
| `api/http/HttpApiClient.ts` | LIFT(수정) | `web/src/api/http/HttpApiClient.ts` | `getGraph`(If-None-Match/ETag)+`subscribe`(1.5s 폴링, visibility gating) 유지; POST/PUT·`notify()`·messages 폴링 삭제 |
| `store/useStore.ts` | LIFT(수정) | `web/src/store/useStore.ts` | `subscribe→load` 폴링·offline 플래그 유지; `loadMessages` 및 write 액션(steer/setAutonomy/editPlan) 삭제. 실시간 반영은 `/graph` ETag 조건부 GET |
| `components/review/DiffView.tsx` | LIFT(verbatim) | `web/src/components/review/DiffView.tsx` | 순수 client-side unified-diff 렌더, backend-agnostic |
| `components/map/ProjectMap.tsx`, `board/TicketBoard.tsx` | LIFT(수정) | `web/src/components/…` | READ 렌더 표면; saveLayout drag·editPlan·cockpit 진입 write 삭제 |
| `api/mock/MockApiClient.ts` | STRIP | — | executor/lifecycle 시뮬(gateLater/classifyMock/approvePlan). 읽기 뷰어는 라이브 GET만(오프라인은 StaticApiClient) |
| `components/plan/PlanApproval.tsx`, `review/ReviewPane.tsx`(액션부), `AutonomyDial.tsx`, `channel/ChannelPanel.tsx` | STRIP | — | 쓰기 표면(승인/리뷰 게이트/자율 다이얼/steer 작성기·채널 패널) |

### 신규(NEW) 컴포넌트 요약

| 파일 | 역할 | 인접 재사용 |
|---|---|---|
| `mcp_server/server.py`,`tools.py` | FastMCP 앱 + 17개 도구: `ensure_project`,`list_projects`,`create_ticket`,`list_tickets`,`set_ticket_status`,`reprioritize`,`set_active_ticket`,`add_task`,`set_task_status`,`link_code`,`link_test`,`block_task`,`unblock_task`,`remember`,`recall`,`get_ticket`,`get_graph` | `brain_core.store`/`memory` 직접 호출(`from brain_core.*`) |
| `brain_cli/main.py` | 훅이 부르는 결정적 CLI: `brain record-commit`,`brain check-sync --engine {claude\|codex}`,`brain recall`,`brain session-context`,`brain sync-md` | `git.diff_of_commit`+`diff_ingest.apply_diff(source_id=…)`+`memory` |
| `hooks/.brain/hooks/*.sh` + `hooks/claude/settings.json` + `hooks/codex/hooks.json` | 엔진-중립 얇은 런처(대상 레포 `.brain/hooks/`) + 등록 템플릿(대상 레포 `.claude/settings.json` / 루트 `hooks.json`): SessionStart/UserPromptSubmit/PostToolUse(commit)/Stop/PreToolUse | — |
| `brain_core/config.py`,`migrations/` | `BRAIN_*` env + `DATABASE_URL` 로딩, Alembic DDL(CHECK/trigger 포함) | — |
| `skills/project-tracker/` | Claude 스킬 + `AGENTS.md`(Codex): 의도만(강제는 훅) | — |
| `read_api/main.py`,`revision.py` | 웹 뷰 급전용 read-only GET(`get_graph`/`step_detail`)+ETag(교차 프로세스 안전) | `store.get_graph`,`store.step_detail`,`revision.py`(max updated_at) |

> 이관 규모: 코드 라인의 ~90%가 데이터 계층 LIFT다. STRIP 대상(executor/lifecycle/steer/intent/planner/llm/channel)은 v3 버그가 집중됐던 소비자층이며 데이터 척추의 소유자가 아니다(강제 삭제해도 `brain_core`는 무손상). 신규 코드는 MCP 도구 표면·`brain` CLI·훅 런처 3종에 집중된다.

---

## 3. MCP 도구 표면 (시그니처)

> 이 절은 MCP 서버가 에이전트에게 노출하는 **17개 도구의 정확한 계약**(파라미터 · 반환 · 부작용 · 에러)을 확정한다. 모든 도구는 v3의 `graph/store.py` · `graph/diff_ingest.py` · `services/memory.py` 실함수를 얇게 감싸며(Phase 0에서 `brain_core`로 리프트), **새 로직을 만들지 않는다**. 시그니처는 Plan §4·§2, rough-2 §4를 데이터 계층 recon(§1 스키마 · §2 패키지 맵)에 못박은 것이다.

### 서버 부트스트랩 (FastMCP)

공식 MCP SDK의 `FastMCP` 인스턴스 하나가 서버다. v3 `api/app/main.py`의 FastAPI/라이프사이클/`reconcile_stale_execution` 부팅은 **폐기**하고(‑ transient `executing` 상태가 없어져 크래시‑recovery 자체가 불필요, Plan §2.2), 남는 부팅은 `logging.basicConfig` + `db.init_db()` + **임베딩 정합 reconcile 1회**다.

```python
# mcp_server/server.py   (패키지 맵 §2: mcp_server/, 도구 본문은 mcp_server/tools.py)
from contextlib import contextmanager
from mcp.server.fastmcp import FastMCP
from brain_core.db import SessionLocal, init_db     # Phase 0 리프트 (engine/Session/Base) — 구 app.db
from brain_core.memory import MEMORY                # LazyMemory 싱글턴 (첫 호출 시 BRAIN_EMBEDDINGS 로드) — 구 app.routers.memory

mcp = FastMCP("agent-brain")

@contextmanager
def _session():                                    # 도구마다 세션 1개, 성공 시 commit (그래프 트랜잭션)
    db = SessionLocal()
    try:
        yield db; db.commit()
    except Exception:
        db.rollback(); raise
    finally:
        db.close()

def main():
    init_db()                                      # Base.metadata + pgvector 확장 (db/init/01-extensions.sql)
    reconcile_embeddings()                          # 아래 §쓰기 규칙: 고아 벡터 삭제 + reindex_pending 노드 재색인
    mcp.run()                                       # stdio transport (Claude/Codex가 spawn)
```

- **세션 규율:** 그래프 쓰기는 모두 `with _session() as db:` 안에서 `store.*(db, ...)`를 호출하고 **먼저 커밋**한다. v3 `store.py`는 항상 `Session`을 명시 인자로 받으므로(전역 세션 없음) 그대로 맞물린다.
- **DB(NFR1 단일 소스):** `DATABASE_URL`(기본 `sqlite+pysqlite:///:memory:`, prod `postgresql+psycopg://…`). **MCP 서버와 `brain` CLI는 동일한 `DATABASE_URL`·동일 pgvector 컬렉션 `brain_memory`를 해석**한다(부트스트랩에서 두 값을 로그로 찍어 상호 확인 — 두 프로세스가 서로 다른 Postgres/컬렉션을 물면 NFR1 위반). id/ref 컬럼은 **unbounded `text`**(NFR4 — v3 `VARCHAR(64)` 오버플로 교훈, `Node.id`/`Edge.id/src/dst`).
- **읽기 도구 병렬화:** `list_*`/`get_*`/`recall`은 순수 GET이라 부작용 없음. 쓰기 도구만 commit + 재인덱싱 경로를 탄다.

### cwd 프로젝트 auto‑감지 (FR1)

`ensure_project`와 SessionStart 훅(`brain session-context`)이 공유하는 해석기. **git remote 우선, 경로 fallback**:

```python
def detect_project_ref(cwd: str) -> dict:
    top    = _git(cwd, "rev-parse", "--show-toplevel")     # repo 루트
    remote = _git(cwd, "remote", "get-url", "origin")       # 없으면 None
    key    = _normalize_remote(remote) or top               # git@…:u/r.git → github.com/u/r
    return {"key": key, "slug": slugify(basename(remote or top)), "remote": remote, "path": top}
```

- `_git`은 `brain_core.git::_git`(v3 `git/repo.py::_git` subprocess 래퍼) 재사용. `slugify`는 `brain_core.rules::slugify`(v3 `services/planner.py`, 한글 안전, fallback='project') 재사용.
- **매칭:** 기존 프로젝트는 `Node(kind='project')` 중 `data->>'remote' == key` 또는 `data->>'path' == key`로 조회. 없으면 신규.
- **신규 slug 충돌:** `store.unique_slug(db, base)`로 `base`, `base-2`, … 확보.

### 쓰기 → 커밋 후 즉시 재인덱싱 규칙 (NFR2)

`content`(장문 원문)를 쓰는 도구(`remember`, 향후 note 편집)는 **같은 요청 경로에서** 재인덱싱을 마친 뒤 반환한다. 배치·비동기 금지. 단, **그래프 트랜잭션이 커밋된 뒤에** 재인덱싱한다 — pgvector는 langchain 자체 커넥션으로 즉시 커밋되어 `db` 세션과 원자적이지 않으므로(고아 벡터/무벡터 노드 방지), 순서를 **노드 커밋 → 벡터 색인**으로 고정한다.

```python
def _reindex(node) -> int:                          # 그래프 tx가 이미 커밋된 뒤 호출되는 표준 꼬리
    if node.kind not in ("decision", "note") or not node.content:
        return 0
    try:
        MEMORY.reindex_node(node.id, node.content,   # delete-then-reinsert (§1.3 계약, ix_embedding_node_id)
            {"node_id": node.id, "project_id": node.project_id, "kind": node.kind})
        promote_project_node(node, MEMORY)           # v3 promotion.py 패턴 — on-write md (BRAIN_WIKI_ROOT 설정 시만)
        return MEMORY.chunk_count(node.id)
    except Exception:
        _mark_pending(node.id)                       # node.data['reindex_pending']=True → 다음 reconcile가 복구
        return 0
```

- **delete-then-reinsert(축소 편집 대응):** `MEMORY.reindex_node`는 색인 전에 `DELETE FROM langchain_pg_embedding WHERE cmetadata->>'node_id'=:id`(`ix_embedding_node_id`)로 해당 노드의 **모든** 기존 청크를 제거한 뒤 `index_text`(청킹 `RecursiveCharacterTextSplitter(800/80)`, 안정 청크 id `{node_id}:{i}`)로 재삽입한다. 안정 id UPSERT만으로는 **원문이 짧아질 때** 옛 꼬리 청크(`{node_id}:{i}`, i≥새 청크수)가 잔존해 오래된/모순된 recall 히트가 남으므로, 삭제 단계가 필수다.
- **커밋 후 색인 + reconcile:** 그래프 커밋이 실패하면 벡터도 없다(순서 보장). 벡터 색인이 실패하면 `node.data.reindex_pending`가 남고, 부트스트랩 `reconcile_embeddings()`가 (a) `cmetadata->>'node_id'`가 실존 노드에 없는 **고아 벡터를 삭제**하고 (b) `content`가 있으나 `reindex_pending`이거나 청크가 0인 노드를 **재색인**한다. `{node_id}:{i}` 안정 id 덕에 재실행은 멱등.
- v3 `memory.index_decision`(Session+Node 결합)은 **쓰지 않는다** — `index_text`/`reindex_node`(모델‑불가지, text‑in) 직접 호출로 재추상화(구 `index_decision`→`memory.index_record` 일반화, recon strip 지시).
- md export는 `BRAIN_WIKI_ROOT` 미설정 시 no‑op(`_wiki_dir` → None). 단방향, 읽기 미러(NFR1).

### 에러 규약 (일관)

모든 도구는 실패 시 `BrainError(code, message, hint)`를 던지고, `@mcp.tool` 래퍼가 이를 MCP 도구 에러 결과(`isError=True`, `{"error":{"code","message","hint"}}`)로 변환한다. **성공은 평문 dict, 실패는 이 봉투** — 단일 규약.

| code | 발생 | hint |
|---|---|---|
| `NO_ACTIVE_PROJECT` | 프로젝트 미지정 & cwd 감지 실패 | `ensure_project` 먼저 |
| `PROJECT_NOT_FOUND` | 존재 않는 project id | `list_projects`로 확인 |
| `TICKET_NOT_FOUND` / `TASK_NOT_FOUND` | 존재 않는 node id | `list_tickets`/`get_ticket` |
| `INVALID_STATUS` | 라이프사이클 밖 상태값 | 허용 enum 표기 |
| `INVALID_KIND` | remember의 kind ∉ {decision,note} | — |
| `NO_OBJECTIVE` | project 노드 부재로 티켓 부착 불가 | `store.add_ticket` None 반환을 승격 |
| `GIT_NO_REMOTE` | auto‑감지 시 remote·toplevel 모두 없음 | 경로 명시 |
| `AMBIGUOUS_PROJECT` | remote 매칭 다중 | slug 명시 |

- 구현: `SQLAlchemy` 예외 → `INTERNAL`, `store.*`의 `None` 반환(예: `add_ticket`/`set_project_meta`) → 위 도메인 코드로 승격. v3 `retrieve()`의 `NaN`(zero‑norm) 방어(→ `[]`)는 그대로 계승되어 `recall`이 500 대신 빈 결과를 낸다.

### 도구 → v3 심볼 매핑 (한눈)

| MCP 도구 | 감싸는 v3 심볼 (파일) | 성격 |
|---|---|---|
| `list_projects` | `store.list_projects` | 그대로 |
| `ensure_project` | `detect_project_ref`+`unique_slug`+`create_project` (`store.py`) | 조합 |
| `create_ticket` | `store.add_ticket` / `next_ticket_id` | 그대로(+status→`data`) |
| `list_tickets` | `store.neighbors`(project,out) filter kind=ticket + `ticket_order` | 조합 |
| `set_ticket_status` | 신규 얇은 setter (`Node.data['status']` write) | 신규(범용) |
| `reprioritize` | `ordering` write + `ticket_order`(read) | 신규(범용) |
| `set_active_ticket` | project 노드 `data.active_ticket` write | 신규(범용) |
| `add_task` | `add_ticket` 패턴 이식(kind=task, id `{tid}-s{n}`) | 이식 |
| `set_task_status` | 신규 얇은 setter (`Node.status` write) | 신규(범용) |
| `link_code` | `diff_ingest` 노드/엣지 upsert 패턴 (`cr:{path}`,`touches`) | 이식 |
| `link_test` | 동 (`test:{path}`,`tested_by`, `_is_test_path`) | 이식 |
| `block_task` / `unblock_task` | status setter + `data.reason` (+`blocks` edge) | 신규(범용) |
| `remember` | `memory.index_text`/`reindex_node` + `_reindex` + Node upsert | 조합 |
| `recall` | `memory.retrieve` / `context_packet` | 그대로 |
| `get_ticket` | `neighbors` + `step_detail`(diff/decision 추출) | 조합 |
| `get_graph` | `store.get_graph` | 그대로 |

id 포맷(전부 unbounded text): project=`{slug}`, ticket=`{slug}-{n}`(`next_ticket_id`), task=`{ticket_id}-s{n}`, code=`cr:{path}`, test=`test:{path}`, decision/note=`{slug}:{kind}:{n}`. edge id는 v3처럼 결정적 합성(`has-…`, `subdivides:…`, `touch:{task}:{path}`, `tested_by:{task}:{path}`, `blocks:{a}:{b}`) → 재적용 멱등.

---

### 프로젝트 도구

**`list_projects() -> list[dict]`** — `store.list_projects(db)` 그대로.
- 반환: `[{projectId, title, description, tickets, tasks, blocked}]`. v3의 `steps`→`tasks`, `awaiting`→`blocked`(라이프사이클 재정의)로 파생 카운트만 교체. 포트폴리오 대시보드 소스(Plan §6‑6).
- 부작용: 없음. 에러: 없음(빈 리스트 가능).

**`ensure_project(path: str | None = None, remote: str | None = None, title: str | None = None) -> dict`**
- 감싸는 것: `detect_project_ref(path or cwd)` → 매칭 실패 시 `store.unique_slug` + `store.create_project(db, slug, title, tickets=[], description)`.
- 파라미터: 인자 전무 시 **cwd 기반 auto‑감지**(FR1). `remote`/`path` 명시 시 그것으로 키.
- 반환: `{id, title, created: bool, remote, path}`. 기존 매칭이면 `created=False`(idempotent — `create_project`는 slug가 이미 project 노드면 no‑op 병합).
- 부작용: 신규 시 `Node(kind='project')` 1개(+`data.remote/path`). SessionStart 훅이 이 도구를 먼저 호출해 부팅 컨텍스트를 만든다.
- 에러: `GIT_NO_REMOTE`(auto인데 remote·toplevel 모두 없음), `AMBIGUOUS_PROJECT`.

### 티켓 도구 (= 보통 git 브랜치)

**`create_ticket(project: str, title: str, intent: str = "", branch: str | None = None) -> dict`**
- 감싸는 것: `store.add_ticket(db, project, title, intent)`(백로그 끝에 append, `has` edge 생성, 신규 ticket id 반환).
- 차이: v3의 `status='planning'`(구 `label`) 대신 **티켓 상태를 `Node.data['status']`에 저장**(초기 `backlog`). `branch` 지정 시 `Node.data.branch = branch`(브랜치=티켓 앵커, rough-2 §5.6). `title`은 v3 `label`→`title` 개명 스키마(§1)에 기록.
- 반환: `{id, order}`. 부작용: `Node(kind='ticket')` + `Edge(kind='has', src=project, dst=ticket)`.
- 에러: `NO_OBJECTIVE`(`add_ticket`가 None → project 노드 없음), `PROJECT_NOT_FOUND`.

**`list_tickets(project: str, status: str | None = None) -> list[dict]`**
- 감싸는 것: `store.neighbors(db, project, project, 'out')` → `kind=='ticket'` 필터 → `store.ticket_order`로 정렬.
- 반환: `[{id, title, status, order, branch, activeTicket: bool}]`(`ordering` 오름차순). `status`는 `data.status`가 있으면 그 값, 없으면 자식 task 집계로 파생(§1 `ticketDisplayStatus`). `status` 인자로 필터.
- 부작용: 없음. 에러: `PROJECT_NOT_FOUND`.

**`set_ticket_status(ticket: str, status: str) -> dict`** — 신규 얇은 setter(`db.get(Node, ticket)` → `.data['status']=status`, JSON 재할당으로 SQLAlchemy 추적).
- 허용 enum `TICKET_STATUS = {backlog, active, done}`(task보다 단순). **저장 위치 recon:** 티켓 status는 `nodes.status` 컬럼이 **아니라** `Node.data['status']`에 둔다 — `nodes.status` 컬럼과 `nodes_status_chk`(§1: `backlog|in_progress|review|done|blocked`)는 **task 전용**이므로 `'active'`를 컬럼에 쓰면 CHECK 위반이다. 티켓 노드의 `status` 컬럼은 `NULL` 유지(§1의 "비‑task 노드는 status NULL, 파생 표시" 규칙 준수), 명시 상태는 `data.status` 오버라이드로 존재.
- 반환: `{id, status}`. 에러: `TICKET_NOT_FOUND`, `INVALID_STATUS`(∉`TICKET_STATUS`).

**`reprioritize(ticket: str, before: str | None = None) -> dict`**
- 감싸는 것: `Node.ordering`(double precision 컬럼) write. 읽기는 `store.ticket_order`가 `ordering`/id 접미사에서 파생 — recon 명시: v3엔 전용 reorder 함수가 없고 **`ordering` 기록이 재정렬**이다.
- 동작: `before` 티켓 앞에 오도록 인접 두 `ordering`의 중간값 부여; `before=None`이면 백로그 맨 앞.
- 반환: `{id, order}`. 부작용: 대상 티켓 1행 `ordering` 갱신. 에러: `TICKET_NOT_FOUND`.

**`set_active_ticket(ticket: str) -> dict`** — 브랜치 앵커 오버라이드(rough-3 §A#3, 활성티켓 > 브랜치추론).
- 감싸는 것: 소속 project 노드의 `data.active_ticket = ticket` write(`store.owning_path`로 project 확인). 전역 `Setting`(project_id 없음)이 아니라 project 노드에 저장 — 프로젝트 스코프 유지. (필드명 `data.active_ticket`은 §4 훅과 공유하는 canonical 키.)
- 반환: `{project, activeTicket}`. 에러: `TICKET_NOT_FOUND`.

### 태스크 도구

**`add_task(ticket: str, title: str, intent: str = "", acceptance: list[str] | None = None) -> dict`**
- 감싸는 것: `add_ticket` 패턴을 kind=task로 이식 — task id `{ticket}-s{n}`(v3 step id 포맷), `Edge(kind='has', src=ticket, dst=task)`, `data={intent, acceptance}`.
- 초기 status = `backlog`(transient `executing` 없음, Plan §2.3). task status는 `nodes.status` 컬럼(§1 `nodes_status_chk` 적용). 반환: `{id}`. 에러: `TICKET_NOT_FOUND`.

**`set_task_status(task: str, status: str) -> dict`** — 신규 setter(`Node.status` write).
- 허용 `TASK_STATUS = {backlog, in_progress, review, done, blocked}`(Plan §2.3 칸반 컬럼, `nodes_status_chk`와 동일 집합). v3의 `review_step`/`_REVIEW_NEXT` 게이트는 **폐기** — 승인은 대화로(Plan §3.3), 상태 전이는 자유 setter.
- 반환: `{id, status}`. 에러: `TASK_NOT_FOUND`, `INVALID_STATUS`.

**`link_code(task: str, path: str) -> dict`** / **`link_test(task: str, path: str) -> dict`**
- 감싸는 것: `diff_ingest.apply_diff`(구 `apply_step_diff`)의 노드/엣지 upsert 알맹이를 수동 링크로 이식. `link_test`는 `_is_test_path`/`_TEST_RE` 판정과 동일 규약.
- `link_code`: `Node(id='cr:{path}', kind='code', title=path)` upsert + `Edge(id='touch:{task}:{path}', kind='touches', src=task, dst='cr:{path}')`.
- `link_test`: `Node(id='test:{path}', kind='test', title=path)` + `Edge(id='tested_by:{task}:{path}', kind='tested_by', …)`.
- (`title=`는 v3 `label`→`title` 개명 스키마 준수 — `label` 컬럼은 존재하지 않는다, §1/§8.)
- **멱등**: 같은 (task,path) 재링크는 DB no‑op(결정적 id). 반환: `{createdNodeIds, createdEdgeIds}`(v3 `apply_diff` 반환 shape). 에러: `TASK_NOT_FOUND`.
- 주의: 커밋 경로의 **자동** 링크는 PostToolUse 훅(`brain record-commit`)이 `diff_ingest.apply_diff(source_id=task)`를 직접 부른다(도구 중복 호출 금지, project-tracker 스킬 §7). 이 두 도구는 **수동 보정**용.

**`block_task(task: str, reason: str) -> dict`** — `set_task_status(task,'blocked')` + `Node.data['prev_status']`(현 status 저장) + `Node.data['reason']=reason`(+선택 `Edge(kind='blocks')`). 반환 `{id, status:'blocked', reason}`. 에러: `TASK_NOT_FOUND`.
**`unblock_task(task: str) -> dict`** — status를 `data.prev_status`(block 시 저장) 또는 `in_progress`로 복원, `data.reason` 제거. 반환 `{id, status}`. 에러: `TASK_NOT_FOUND`.

### 지식 도구 (RAG)

**`remember(project: str, text: str, kind: str = "decision", refs: list[str] | None = None) -> dict`**
- 감싸는 것: `Node(kind∈{decision,note}, content=text, data={refs})` upsert → `_session` 커밋 → **커밋 후** `_reindex(node)`(= `MEMORY.reindex_node` delete-then-reinsert + on‑write md). 부작용은 **Postgres 쓰기 → 즉시 재인덱싱**(NFR2, 커밋 후 순서).
- 반환: `{id, indexed: int}`(indexed=재삽입된 청크 수). 색인 실패 시 `indexed=0`이고 `data.reindex_pending`가 남아 reconcile가 복구. 에러: `INVALID_KIND`(∉{decision,note}), `PROJECT_NOT_FOUND`.
- 노트: v3 `index_decision`/`promote_project`의 Session+Node 결합은 걷어내고 `index_text`/`reindex_node`(text‑in) 직접 호출로 재추상화(구 `index_decision`→`memory.index_record`).

**`recall(query: str, project: str | None = None, k: int = 5) -> list[dict]`**
- 감싸는 것: `MEMORY.retrieve(query, k)`. `project` 지정 시 metadata `project_id` post‑filter.
- 반환: `[{title, snippet, node_id, score}]`(v3 retrieve의 `{text,metadata,score}` 매핑; snippet=`text[:280]`, title=metadata `wiki_path`/`node_id`). **dangling 방어:** `metadata.node_id`가 실존 `nodes.id`에 해석되지 않는 히트(reconcile 이전의 고아 벡터)는 드롭 — 존재하지 않는 node를 노출하지 않는다. UserPromptSubmit 훅은 `MEMORY.context_packet(query,k)`(마크다운 블록)를 대신 주입.
- 부작용: 없음. 에러: 없음 — `NaN`(zero‑norm) 방어로 빈 `[]` 반환(v3 계승, 500 아님).

### 조회 도구 (뷰/스킬용)

**`get_ticket(ticket: str) -> dict`**
- 감싸는 것: `store.neighbors`(ticket,out)로 task/decision/code/test 수집 + 각 task는 `store.step_detail`의 diff/decision 추출 로직 재사용.
- 반환: `{id, title, status, branch, tasks:[{id,title,status,acceptance}], decisions:[...], code:[...], test:[...]}`(`status`는 `data.status`/파생). 부작용 없음. 에러: `TICKET_NOT_FOUND`.

**`get_graph(project: str) -> dict`** — `store.get_graph(db, project)` 그대로.
- 반환: `{nodes:[{id,kind,title,status,data}], edges:[{id,from,to,kind}]}` — **웹 read‑only 뷰와 동일 소스**(Plan §2.1, FR8; `title`은 개명 스키마). 부작용 없음. 에러: `PROJECT_NOT_FOUND`(빈 그래프 대신 코드 승격은 선택).

---

### v3 대비 재정의 요약 (엔진 강제와의 계약)

- **폐기된 상태/게이트:** transient `executing`(→ 크래시‑stuck 소멸), `review_step`/`approve_plan`/`_REVIEW_NEXT` HITL 게이트, `next_ticket`(executor 루프). set_*_status 도구가 자유 전이를 담당하고, 승인은 대화로.
- **kind 어휘 재정의:** v3 `objective→project`, `step→task`, `code_region→code`. edge는 `has|subdivides|touches|tested_by|decided|blocks` — `subdivides`는 task 하위분해 유지, `decided`→remember 링크, `blocks` 신규, `produced` 폐기. Node/Edge ORM(`brain_core/models.py`)·`get_graph`·`diff_ingest`·`memory`는 **어휘만 바뀌고 구조는 그대로 리프트**.
- **훅과의 분업:** 자동 기록(커밋→task/link)은 PostToolUse 훅이 `diff_ingest.apply_diff(source_id=…)`를 직접 호출 — MCP 도구는 대화 주도의 **명시적** 생성/보정과 조회만. 미기록 차단은 Stop 훅 `brain check-sync`(도구 아님).

---

## 4. brain CLI & 훅 (엔진 중립)

> 강제(enforcement)의 몸통. 한 벌의 `brain` CLI(Python/Typer, 로직은 바이너리)와 그것을 부르는 **얇은 런처**를 Claude Code와 Codex 양쪽 훅에 **등록만 다르게** 건다. 이벤트 이름은 사실상 동일하고, 실제로 갈라지는 곳은 **두 군데뿐** — (1) 편집 도구 이름(Claude `Edit`/`Write` vs Codex `apply_patch`), (2) `Stop` 차단 출력 포맷(Claude `exit 2`+stderr vs Codex 구조화 "force continuation" JSON). 이 둘을 `brain check-sync --engine {claude|codex}`가 흡수한다. 판정 로직은 공유. **단, Codex 훅 메커니즘의 대칭성은 가정이 아니라 검증 대상이다(§Codex 역량 프로브).**

### 설계 원칙 (얇은 런처 + 바이너리 로직)

- **런처는 얇게, 로직은 `brain` 바이너리에.** 훅에 등록되는 스크립트(`.brain/hooks/*.sh`)는 stdin을 그대로 `brain <cmd>`에 넘기는 3~4줄짜리 고정 파일이다. 로직을 런처에 넣지 않는 이유는 rough-3 §B.2: **Codex는 non-managed 커맨드 훅을 현재 해시로 신뢰 고정(trust-pin)** 하므로, 스크립트가 바뀔 때마다 재신뢰가 필요하다. 런처를 인자만 다른 고정 파일로 두면 로직을 아무리 고쳐도(=`brain` 패키지 업데이트) 재신뢰가 안 뜬다.
- **DB/서비스는 MCP 서버와 공유.** `brain`은 MCP 서버와 **같은 `brain_core.store`/`brain_core.memory` 서비스, 같은 Postgres**(`DATABASE_URL`)를 직접 호출한다. HTTP 홉 없음. **NFR1(단일 소스) 보장:** 부팅 시 `brain`과 MCP 서버가 **동일한 `DATABASE_URL`과 동일한 pgvector 컬렉션(`brain_memory`)**을 resolve하는지 어서션(불일치 시 명시적 실패). 별칭 env var 없음 — `DATABASE_URL` 하나만.
- **엔진 감지.** `--engine` 미지정 시 `BRAIN_ENGINE` 환경변수 → 없으면 stdin JSON의 필드 형태로 추론(폴백). 훅 등록 시 명시 권장.
- **모든 커맨드는 stdin으로 훅 이벤트 JSON을 받고**, stdout(주입 텍스트/JSON) + exit code(차단)로 응답한다.
- **엔진 중립 어휘.** 노드/엣지/상태 어휘는 §데이터 스키마와 동일: node kind `project|ticket|task|decision|note|code|test`, edge kind `has|subdivides|touches|tested_by|decided|blocks`(여섯 종 전부), task status `backlog|in_progress|review|done|blocked`. `brain`이 만드는 그래프도 이 어휘를 벗어나지 않는다(ticket→task 엣지 = `subdivides`, task→code = `touches`, task→test = `tested_by`).

### 환경변수 (canonical)

| 변수 | 의미 | 비고 |
|---|---|---|
| `DATABASE_URL` | Postgres+pgvector 접속(그래프+임베딩 공용) | MCP 서버와 **동일 값**. 별도 `BRAIN_DB_URL` 없음 |
| `BRAIN_EMBEDDINGS` | 임베딩 백엔드 선택 | §RAG와 동일. 컬렉션명 고정 `brain_memory` |
| `BRAIN_WIKI_ROOT` | `sync-md` on-write 마크다운 export 루트 | 미설정 시 `sync-md` no-op(데모 안전). §2 rename 준수 |
| `BRAIN_ENGINE` | `claude`\|`codex` 엔진 힌트 | `--engine` 미지정 시 폴백 |
| `BRAIN_STRICT` | `1`이면 PreToolUse 편집 가드 활성(기본 off) | |
| `BRAIN_OFF` | `1`이면 모든 차단 훅 즉시 통과(주입은 유지) | escape hatch |

### brain CLI 커맨드

| 커맨드 | 호출 훅 | 입력(stdin) | 출력/부작용 |
|---|---|---|---|
| `brain session-context` | SessionStart | `{cwd, session_id, source}` | stdout: 부팅 컨텍스트(활성 프로젝트/티켓/열린 태스크/최근 결정). DB: `ensure_project` |
| `brain recall` | UserPromptSubmit | `{cwd, prompt, session_id}` | stdout: RAG top-k 주입 텍스트. 부작용: 원장 턴-시작 마킹(읽기 전용 조회) |
| `brain record-commit` | PostToolUse(git commit) | `{cwd, tool_input.command, ...}` | DB: diff 인제스트 → 태스크 done + code/test 링크. stdout: 요약(선택) |
| `brain check-sync --engine {claude\|codex}` | Stop | `{cwd, session_id, stop_hook_active}` | 정합이면 exit 0. 미기록이면 **엔진별 차단 출력** |
| `brain sync-md` | (record-commit/remember 내부 or 수동) | `{project, node_id}` | 파일: `${BRAIN_WIKI_ROOT}/<project>/<slug>.md` on-write 덮어쓰기 |

각 커맨드의 IO는 아래에서 상세화한다.

#### `brain session-context`
- **입력:** `{cwd, session_id, source}` (Claude `source ∈ startup|resume|clear`; Codex 동등 필드).
- **로직:**
  1. `ensure_project(cwd)` — `git -C {cwd} remote get-url origin`(없으면 repo 경로)로 프로젝트 slug 결정. `store.unique_slug` + `store.create_project` 재사용, kind=`project`(v3의 `objective` 대체).
  2. **브랜치 → 활성 티켓 판정(§앵커 규칙).** 브랜치는 `git -C {cwd} symbolic-ref -q --short HEAD`로 취득. **detached HEAD 처리:** `symbolic-ref`가 실패하거나 결과가 `HEAD`이면(rebase/bisect/`checkout <sha|tag>`/CI 체크아웃) 브랜치 앵커를 **비활성화** — `main`/`master`와 동일 취급으로 티켓을 추론하지 않고, 프로젝트 노드 `data.active_ticket`(`set_active_ticket`가 세팅) 우선. 브랜치도 없고 `active_ticket`도 없으면 주입 텍스트에 "브랜치=티켓 없음(또는 detached), `create_ticket`/`set_active_ticket` 필요" 힌트.
  3. 활성 티켓의 `status ∈ {backlog,in_progress,review,blocked}` 태스크 목록 + 최근 `kind=decision` 노드 top-N을 `store.get_graph`/`store.neighbors`로 수집.
- **출력:** stdout에 마크다운 블록. exit 0. (주입 방식은 §엔진 차이.)

#### `brain recall`
- **입력:** `{prompt, cwd, session_id}`.
- **로직:** `ensure_project(cwd)`로 project 스코프 → **`MemoryStore.context_packet(prompt, k)`** 그대로 호출(헤더 `## Relevant prior knowledge` 재사용). `MemoryStore.retrieve`의 NaN 방어(zero-norm → `[]`)와 CJK-safe `DeterministicEmbeddings`(`\w+` 토큰) 그대로 유효. 컬렉션은 `brain_memory`.
  - **댕글링 방어(§NFR2/일관성):** `retrieve`가 반환한 hit의 `cmetadata->>'node_id'`가 현재 `nodes`에 존재하지 않으면 **그 hit를 드롭**(고아 벡터를 recall 결과로 노출하지 않음). 존재 조회는 `ix_embedding_node_id` 기반 조인.
- **부작용:** 세션 원장에 "턴 시작" 마킹(§check-sync가 이번 턴 커밋/편집을 계산).
- **출력:** context_packet 문자열을 stdout으로. 비었으면 stdout 없이 exit 0(주입 스킵). **절대 차단하지 않음**(recall 실패가 턴을 막으면 안 됨).

#### `brain record-commit` (v3 `diff_ingest` 리프트)
- **입력:** `{cwd, tool_input.command}` — `command`가 `git commit`인지 런처/훅 매처가 이미 필터하지만, `brain`도 재확인(`git commit`이 아니면 no-op exit 0).
- **로직 (recon diff-git-layer 리프트):**
  1. `repo = cwd`, `project = ensure_project(cwd)`, `ticket = 활성 티켓 판정(§앵커)`.
  2. **티켓이 없는 경우(main/master/detached, 미지정) 명시 처리:** 커밋을 **절대 드롭하지 않는다.** 프로젝트별 기본 티켓 `{slug}-unassigned`(kind=ticket, 없으면 lazy 생성)에 태스크를 붙이고 stdout에 **경고**("활성 티켓 없음 → unassigned에 귀속, `set_active_ticket` 권장") 출력. check-sync가 이 상황을 플래그(§판정)한다. → FR4(모든 커밋 인제스트)를 main 케이스에서도 보장.
  3. **base sha / diff 범위 결정 (핵심 수정):** 자동 per-commit 경로는 **`head = repo.head_sha(cwd)`의 부모 대비 diff를 1차 경로로 사용** — `diff_text = repo.diff_of_commit(cwd, head)`(내부적으로 `HEAD^` 해석, 진짜 루트 커밋일 때만 `EMPTY_TREE` 폴백). **`EMPTY_TREE`를 일반 폴백으로 쓰지 않는다.** 기존 리포에 처음 붙을 때 `diff_since(cwd, None)`=`git diff EMPTY_TREE HEAD`로 전체 트리를 한 태스크의 `touches`로 오염시키는 버그(전체 파일이 `cr:{path}`로 링크됨)를 차단. 
     - 티켓의 `data.last_sha`가 있으면 범위 커밋(여러 개)에는 `diff_since(cwd, last_sha)`도 가능하지만, PostToolUse는 단발 커밋 신호이므로 **`diff_of_commit(cwd, head)`가 기본**. `diff_text == ""`(새 diff 없음)면 skip.
  4. **태스크 매핑(1태스크=1커밋 컨벤션 + 활성 태스크 힌트):** 활성 티켓에 `status=in_progress` 태스크가 있으면 그것을, 없으면 커밋 메시지를 제목으로 **새 태스크 노드 생성**(`store.next_ticket_id` 스타일 id, `kind=task`, ticket→task `subdivides` 엣지).
  5. **diff 인제스트:** **`diff_ingest.apply_diff(db, project_id, source_id=task_id, commit_sha=head, diff_text)`** 호출(v3 `apply_step_diff`에서 리프트·리네임된 함수; `step_id`→`source_id`. `source_id`는 edge `src`와 edge-id 키에만 쓰임). 결과로 `cr:{path}`(kind=code)/`test:{path}`(kind=test) 노드 + `touches`/`tested_by` 엣지가 idempotent upsert. `_is_test_path`/`_TEST_RE`(tests/·`test_*.py`·`*.spec.*` 등) 그대로.
  6. 태스크 `status = done`(사람 확인 원하면 `review`). 티켓 노드 `data.last_sha = head` 갱신. **세션 원장(§check-sync)에 "이번 턴 태스크 기록됨" 마킹.**
  7. (선택) 커밋 메시지에서 결정 문장 추출 시 `remember` 경로(=`memory.index_record` + `sync-md`)로 흘림(강제 아님).
- **트랜잭션 순서 (NFR2 + 크로스-스토어 일관성, 핵심 수정):** 그래프 쓰기(`db`)와 pgvector 쓰기는 **동일 트랜잭션이 아니다**(langchain PGVector가 자체 커넥션 커밋). 따라서 **그래프 커밋을 먼저 확정하고, 그 다음 재인덱싱한다:**
  1. 노드/엣지/상태를 `db`에 쓰고 **`db.commit()` 성공 확인**(CHECK/유니크/커넥션 실패 시 여기서 롤백 → 임베딩은 아직 안 씀 = 고아 벡터 없음).
  2. 커밋 성공 후 `memory.index_record` 실행. **재인덱싱은 delete-then-reinsert**(§NFR2): 대상 노드에 대해 `DELETE FROM langchain_pg_embedding WHERE cmetadata->>'node_id' = :id`(`ix_embedding_node_id` 사용) → 그 다음 `index_text`. 이는 편집으로 청크 수가 **줄어든** 노드의 꼬리 청크(`{node_id}:{i}`, i≥new_count)가 스테일로 남는 문제를 없앤다(stable-id upsert만으로는 shrink 케이스 미해결).
  3. `index_record` 실패 시 노드에 **`data.reindex_pending=true`** 마킹 + 바운디드 재시도 큐잉. `{node_id}:{i}` stable id라 재실행이 idempotent.
- **재조정(reconcile) 패스:** 부팅/주기적으로 (a) `cmetadata->>'node_id'`가 존재하는 노드에 매칭 안 되는 임베딩 삭제, (b) `content`가 있으나 청크 0개이거나 `reindex_pending=true`인 노드 재인덱싱. `recall`은 댕글링 hit를 런타임에도 드롭(위 §recall).
- **출력:** stdout 요약(선택) + exit 0. **PostToolUse는 도구 실행 후이므로 차단 의미 없음**(이미 커밋됨).

#### `brain check-sync --engine {claude|codex}` (핵심 차단기)
- **입력:** `{cwd, session_id, stop_hook_active}`.
- **판정 로직 (편집/커밋 있었는데 대응 태스크 없음 → 차단):** §check-sync 판정 로직 참조.
- **출력:** 정합이면 exit 0(종료 허용). 불일치면 **엔진별 차단 출력**(§엔진 차이).

#### `brain sync-md` (단방향 export, on-write)
- **입력:** `{project, node_id}`.
- **로직:** v3 `promotion.py` 리프트 — `_wiki_dir`(여기선 `BRAIN_WIKI_ROOT` → `Path/<project>/`)로 출력 폴더 결정(**미설정 시 no-op 리턴**, 데모 안전), 노드 하나를 `<slug>.md`(YAML frontmatter: `node_id`/`kind`/`project` + `# {title}\n\n{content}`)로 덮어쓰기. `promote_project`의 Node 쿼리는 **strip**하고 "write+`index_record`" 패턴만 리프트. 단방향(Obsidian 손편집은 다음 export에서 덮어씀, rough-3 §A#4).
- **호출 시점:** `remember`/`record-commit`이 결정 노드를 만들 때 on-write. 스케줄러 없음.

### 훅별 상세 (입력 JSON · 로직 · 출력/차단)

#### SessionStart
- **입력(Claude):** `{session_id, transcript_path, cwd, hook_event_name:"SessionStart", source}`. **Codex:** 동등 이벤트(§Codex 역량 프로브로 필드/주입 확인).
- **로직:** `brain session-context`.
- **출력/주입:** exit 0. stdout 텍스트가 **모델 가시 컨텍스트로 주입**(Claude: `hookSpecificOutput.additionalContext` 또는 평문 stdout). 차단 없음.

#### UserPromptSubmit
- **입력(Claude):** `{session_id, cwd, hook_event_name:"UserPromptSubmit", prompt}`. **Codex:** 동등(주입 경로 확인 대상).
- **로직:** `brain recall`. **부작용으로 세션 원장에 "턴 시작" 마킹** — `turn_start_head = head_sha(cwd)` **그리고 `turn_start_status = sha256(git status --porcelain)`**(§판정 3a의 pre-existing 오탐 방지 베이스라인).
- **출력/주입:** exit 0 + `additionalContext`로 RAG top-k 주입. recall 실패해도 exit 0(차단 금지).

#### PostToolUse (Bash: git commit)
- **매처:** `tool_name == "Bash"` AND `tool_input.command`가 `git commit` 매칭(Claude/Codex 공통 — 커밋 감지는 편집도구 이름과 무관, 둘 다 Bash 커맨드 매칭).
- **로직:** `brain record-commit`.
- **출력:** exit 0(+ 선택 요약). **차단 불가**(사후 훅).

#### PostToolUse (편집 추적 — 원장 `edits` 채움)
- **매처(엔진 차이):** **Claude = `Edit|Write`**, **Codex = `apply_patch`**.
- **로직:** `brain track-edit`(초경량) — 원장 `edits`에 `tool_input.file_path`(또는 apply_patch 대상 경로) append. 이 훅이 없으면 §판정 3c의 `edits` 신호가 항상 비어 git porcelain/head-change에만 의존하게 되므로(오탐 소지), **명시적으로 등록**한다.
- **출력:** exit 0. 차단 없음.

#### Stop
- **입력(Claude):** `{hook_event_name:"Stop", session_id, transcript_path, stop_hook_active}`. **Codex:** 동등한 턴-종료 이벤트(**Stop이 실제로 종료를 막을 수 있는지 §Codex 역량 프로브로 검증**).
- **로직:** `brain check-sync --engine {claude|codex}`.
- **출력/차단(엔진별):**
  - **Claude:** 미기록이면 **`exit 2` + stderr에 사유** → 종료 차단, stderr가 모델에 피드백. 또는 JSON `{"decision":"block","reason":"..."}`.
  - **Codex:** 미기록이면 **구조화 "force continuation" JSON**. exit code 대신 JSON 시그널로 종료를 막는다(가능 여부 프로브 필수).
  - 정합이면 양쪽 exit 0(무출력).
- **재입장 처리(§24 수정 — once-only 탈출 방지):** `stop_hook_active=true`(재입장)여도 **무조건 통과하지 않는다.** 재평가 후:
  - 원장이 "모델이 실제 기록을 시도함"(예: 이번 재입장 사이 `task_recorded=true`로 전이, 또는 새 `edits`/커밋)이면 통과.
  - 아니면 **재프롬프트 카운터 상한 N(기본 2)**까지 재차단하고, 상한 도달 시 통과하되 원장에 **escape 로그**(`stop_escaped:true`) 기록. 무한 종료-차단 루프(NFR6)는 카운터로 방지하되, 단 1회 우회로 강제가 무력화되지 않게 한다.

#### PreToolUse (선택/엄격 편집 가드)
- **매처(엔진 차이):** **Claude = `Edit`/`Write`**, **Codex = `apply_patch`**.
- **로직:** 활성 브랜치에 티켓 없으면(그리고 `main`/`master`·detached가 아니면) deny. `BRAIN_STRICT=1`일 때만 활성화(기본 off).
- **출력/차단:**
  - **Claude:** `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"티켓(브랜치) 먼저 만들어"}}` 또는 `exit 2`.
  - **Codex:** 동등한 deny 결정 JSON.

### Codex 역량 프로브 (엔진 동등성 전제 검증)

엔진 중립 설계는 Codex가 다음을 **Claude와 동일하게 제공한다는 가정 위에** 있고, 각 가정은 load-bearing이다. **가정을 코드에 박기 전에** 현행 Codex 문서/버전에 핀하고, 부팅 시 **역량 프로브**로 확인한다:

| 검증 항목 | 실패 시 degraded 동작(명시) |
|---|---|
| 이벤트 이름/매처 문법(SessionStart/UserPromptSubmit/PostToolUse/Stop/PreToolUse) | 없는 이벤트는 미등록 처리, 해당 강제/주입 비활성 + 경고 로그 |
| SessionStart/UserPromptSubmit/PostToolUse stdout이 모델 가시 컨텍스트(additionalContext류)로 주입되는가 | UserPromptSubmit 주입 불가 시 **RAG recall이 조용히 no-op** → 그 사실을 문서화하고 대체 주입 경로(시스템 프롬프트) 검토 |
| Stop이 구조화 JSON으로 턴 종료를 **실제로 막을 수 있는가** | 막지 못하면 FR5(미기록 차단)가 Codex에 **부재** → detection-only로 강등하고 문서화(무언의 FR10 위반 방지) |

**테스트 강제:** `tests/engine_equiv/`는 DB row 동등성만 보지 말고, **Codex에서 BLOCK이 실제로 차단하는지**(종료가 막혔는지)를 어서트한다. 막지 못하면 테스트가 초록으로 통과해선 안 된다.

### 엔진 차이 (정확히 두 축) 요약

| 축 | Claude Code | Codex CLI |
|---|---|---|
| 이벤트 이름 | SessionStart/UserPromptSubmit/PostToolUse/Stop/PreToolUse | **동일**(프로브 확인) |
| 편집 도구 이름(PreToolUse/편집추적 매처) | `Edit` / `Write` | `apply_patch` |
| Stop 차단 포맷 | `exit 2` + stderr (또는 `{"decision":"block"}`) | 구조화 **force-continuation JSON**(프로브 확인) |
| 커밋 감지 | PostToolUse + Bash 커맨드 매칭 | **동일**(Bash 매칭) |
| 컨텍스트 주입 | SessionStart/UserPromptSubmit/PostToolUse stdout→additionalContext | **동일 가정, 프로브 확인** |
| 등록 파일 | `.claude/settings.json` `hooks` | `hooks.json`(프로젝트 루트) 또는 config `[hooks]` |
| 훅 신뢰 | 자유 | **현재 해시로 trust-pin**(변경 시 재신뢰) → 얇은 런처 필수 |

→ 판정 로직은 공유하고, 갈림은 `--engine`와 편집도구 매처 이름뿐. 프로젝트 스캐폴드가 **두 등록 파일을 함께** 깔되 **같은 런처**를 가리킨다.

### 등록 스니펫 — Claude (`.claude/settings.json`)

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": ".brain/hooks/session-context.sh" } ] }
    ],
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": ".brain/hooks/recall.sh" } ] }
    ],
    "PostToolUse": [
      { "matcher": "Bash",
        "hooks": [ { "type": "command", "command": ".brain/hooks/record-commit.sh" } ] },
      { "matcher": "Edit|Write",
        "hooks": [ { "type": "command", "command": ".brain/hooks/track-edit.sh" } ] }
    ],
    "Stop": [
      { "hooks": [ { "type": "command", "command": ".brain/hooks/check-sync-claude.sh" } ] }
    ],
    "PreToolUse": [
      { "matcher": "Edit|Write",
        "hooks": [ { "type": "command", "command": ".brain/hooks/edit-guard.sh" } ] }
    ]
  }
}
```

### 등록 스니펫 — Codex (`hooks.json` 또는 config `[hooks]`)

`hooks.json` (프로젝트 루트, 같은 런처 지시):

```json
{
  "hooks": {
    "SessionStart":     [ { "command": ".brain/hooks/session-context.sh" } ],
    "UserPromptSubmit": [ { "command": ".brain/hooks/recall.sh" } ],
    "PostToolUse":      [ { "matcher": "Bash",        "command": ".brain/hooks/record-commit.sh" },
                          { "matcher": "apply_patch", "command": ".brain/hooks/track-edit.sh" } ],
    "Stop":             [ { "command": ".brain/hooks/check-sync-codex.sh" } ],
    "PreToolUse":       [ { "matcher": "apply_patch", "command": ".brain/hooks/edit-guard.sh" } ]
  }
}
```

config 인라인 `[hooks]` 변형(동일 매핑):

```toml
[hooks]
SessionStart     = [ { command = ".brain/hooks/session-context.sh" } ]
UserPromptSubmit = [ { command = ".brain/hooks/recall.sh" } ]
PostToolUse      = [ { matcher = "Bash",        command = ".brain/hooks/record-commit.sh" },
                     { matcher = "apply_patch", command = ".brain/hooks/track-edit.sh" } ]
Stop             = [ { command = ".brain/hooks/check-sync-codex.sh" } ]
PreToolUse       = [ { matcher = "apply_patch", command = ".brain/hooks/edit-guard.sh" } ]
```

> 두 등록의 유일한 실질 차이: 편집도구 `matcher`(`Edit|Write` vs `apply_patch`), Stop 런처(`check-sync-claude.sh` vs `check-sync-codex.sh`, 각각 `--engine` 고정). 런처 파일 위치는 양 엔진 공통 `.brain/hooks/`, 등록 파일만 `.claude/settings.json`(Claude) vs 루트 `hooks.json`/config `[hooks]`(Codex). 출처: OpenAI Codex Hooks / Config Reference 문서(§Codex 역량 프로브로 버전 핀).

### 얇은 런처 패턴 (Codex 해시 재신뢰 회피)

각 `.brain/hooks/*.sh`는 **인자만 다른 고정 파일**. 로직은 전혀 없음 → 한 번 신뢰하면 `brain` 패키지를 아무리 고쳐도 재신뢰 불필요.

```sh
#!/usr/bin/env sh
# .brain/hooks/check-sync-codex.sh  — 절대 로직을 넣지 말 것(해시 고정 대상)
exec brain check-sync --engine codex
```
```sh
#!/usr/bin/env sh
# .brain/hooks/record-commit.sh
exec brain record-commit
```
```sh
#!/usr/bin/env sh
# .brain/hooks/track-edit.sh
exec brain track-edit
```

`brain`은 `PATH`의 설치된 콘솔 스크립트(예: `pipx install brain-cli`) → 로직 갱신은 패키지 업그레이드로, 런처 파일 바이트는 불변.

### check-sync 판정 로직 (이번 턴 편집/커밋 vs 태스크)

**세션 원장(turn ledger) 위치 (§worktree 수정).** 스키마 추가 없이 파일로 저장하되, **경로를 하드코딩하지 않는다.** `${cwd}/.git`은 linked worktree에서 **디렉터리가 아니라 파일**(`gitdir: ...`)이므로 `mkdir ${cwd}/.git/brain`이 실패한다. 대신 실제 git 디렉터리를 resolve:

```sh
GITDIR=$(git -C "$cwd" rev-parse --git-common-dir 2>/dev/null) \
  && LEDGER="$GITDIR/brain/turn-${session_id}.json"
```

- worktree/서브모듈에서도 올바른 디렉터리로 해석됨(공용 원장이 필요하면 `--git-common-dir`, 워크트리별 격리가 필요하면 `--git-dir`). resolve/쓰기 실패 시 **fail-safe: 차단하지 말고 통과**(원장 부재로 강제가 크래시하지 않게).

**원장 필드:** `{turn_start_head, turn_start_status_hash, edits:[paths], commits:[sha], task_recorded:bool, reprompt_count:int, bypass?:bool}`.
- **UserPromptSubmit** → 원장 초기화, `turn_start_head = head_sha(cwd)`, `turn_start_status_hash = sha256(git status --porcelain)`.
- **PostToolUse(Edit/Write/apply_patch)** → `track-edit`가 `edits`에 파일 append.
- **record-commit** → `commits`에 sha append, `task_recorded=true`.

**Stop 시 판정(`brain check-sync`):**
1. **escape hatch 우선(NFR6):** `BRAIN_OFF=1` 또는 원장 `bypass:true` → **즉시 exit 0**. 재입장(`stop_hook_active=true`/Codex 동등)은 §Stop 재입장 처리(무조건 통과 아님, 재평가 + 상한 N).
2. `ensure_project(cwd)`; 브랜치로 활성 티켓 판정(§앵커). **detached HEAD**(`symbolic-ref` 실패 또는 abbrev-ref=`HEAD`)는 `main`/`master`와 동일 취급 — **브랜치-없음 차단 규칙에서 제외**하고 편집/커밋 신호 판정으로 폴스루(rebase/bisect 중 무조건 차단 방지). 일반 브랜치인데 **티켓 없음** → 차단("`create_ticket`(=브랜치) 먼저"). `main`/`master`/detached는 기획/대화 허용(편집 신호 없으면 통과).
3. **이번 턴 변경 신호(dirty) 수집 (§pre-existing 오탐 수정):**
   - (a) `git status --porcelain`의 현재 해시가 **`turn_start_status_hash`와 다름**(턴 시작 스냅샷 대비 변한 경로만 this-turn으로 카운트; 턴 이전부터 dirty였던 워킹트리/미추적/빌드산출물은 제외), 또는
   - (b) `head_sha(cwd) != turn_start_head`(이번 턴 커밋 발생), 또는
   - (c) 원장 `edits` 비어있지 않음.
4. **정합 판정:** dirty 신호가 있는데 `task_recorded=false` **그리고** 활성 티켓에 이번 턴 생성/전이된 태스크가 없으면 → **차단**("편집/커밋했는데 대응 태스크 없음"). `unassigned` 티켓 귀속(§record-commit 2)만 있고 활성 티켓 미지정이면 경고 플래그 동반. dirty 없음이거나 `task_recorded=true`면 → **exit 0**.
5. 통과 시 원장 리셋(`reprompt_count` 포함).

미커밋 워킹트리(3a)까지 잡는 이유: 에이전트가 편집만 하고 커밋 안 한 채 종료하려는 경우도 미기록으로 차단(record-commit은 커밋에만 걸리므로). 단 **턴 시작 스냅샷 대비 변화만** 센다(사용자 기존 미커밋 변경으로 인한 오탐 방지).

### escape hatch (NFR6)

훅 차단이 사용자를 완전히 가두면 안 된다. 네 경로:
- **`BRAIN_OFF=1`** 환경변수 → 모든 차단 훅이 즉시 exit 0(주입은 유지). 세션 단위 off.
- **원장 `bypass`** — 사용자가 대화로 "이번엔 기록 없이 끝내"라고 하면 스킬/도구가 원장에 `bypass:true`를 세워 그 턴만 통과.
- **재입장 상한** — `stop_hook_active`(Codex 동등 플래그) 하에서 재평가하되 재프롬프트 상한 N(기본 2) 도달 시 통과+`stop_escaped` 로그(무한 루프 방지 ≠ 1회 우회 허용).
- **엔진 레벨 off** — Claude는 settings에서 훅 제거, Codex는 `requirements.toml`의 `hooks` 키로 관리자 비활성화 가능(사내 배포 유의, rough-3 §B.2).
- **원장 fail-safe** — 원장 디렉터리 resolve/쓰기 불가(권한/worktree 이슈) 시 차단하지 않고 통과.

DB 다운/훅 오발이 턴을 막는 "또 하나의 고장면"(plan §6.1)에 대한 안전판. 강제는 detection-grade이지 샌드박스가 아니므로, 결심한 우회는 가능(수용된 한계).

---

## 5. 읽기 전용 웹 뷰 (Read-only web view)

### 읽기 전용 웹 뷰 (Read-only web view)

> 목표: agent-system-v3의 React 프론트를 **읽기 전용 뷰어**로 리프트한다. 보드(`TicketBoard`)·지도(`ProjectMap`)·도메인 모델(`domain/graph.ts`)·스토어 폴링(`useStore` + `HttpApiClient.subscribe`)은 **그대로 살리고**, 쓰기 경로(플랜 승인·리뷰 게이트·steer·autonomy 다이얼·`MockApiClient`의 executor 시뮬레이션)는 **전부 삭제**한다. 뷰어는 새 Postgres를 얇은 FastAPI GET 계층(`read_api`)으로 읽고, v3와 동일한 1.5초 폴링 + **DB 파생 ETag** 조건부 GET으로 실시간 반영한다. (FR8, NFR1)

### 원칙 (무엇을 지키고 무엇을 버리나)

- **단일 소스 재사용**: 웹 뷰는 MCP 서버/`brain` CLI가 쓰는 것과 **같은 그래프**(`nodes`/`edges`)를 읽는다. 뷰 전용 파생·별도 집계 테이블을 만들지 않는다 (NFR1). read API도 쓰기 프로세스와 **동일한 `DATABASE_URL`**을 가리켜야 하며, 임의의 두 번째 DB env 이름을 도입하지 않는다.
- **읽기 seam만 유지**: v3의 모든 화면은 단일 인터페이스 `ApiClient`(`web/src/api/ApiClient.ts`)에 의존한다. 이 인터페이스를 **READ 절반**(`getGraph`/`getStepDetail`/`owningPath`/`listProjects`/`subscribe`)으로 축소하고, WRITE 절반(`proposePlan`/`approvePlan`/`reviewStep`/`saveLayout`/`setProjectAutonomy`/`setTicketAutonomy`/`steer`/`setProjectRules`/`setProjectModels`/`proposeProject`/`approveProject`/`deleteProject`/`setProjectMeta`/`setProjectRepo`/`getMessages`)은 인터페이스에서 제거한다. (`setPid`는 클라이언트측 라우팅 상태이므로 유지.)
- **메시지 채널 폐기**: v3의 `messages` 테이블은 새 스키마(§1: `dropped table: messages`, `op.drop_table('messages')`)에서 **삭제**되고 §2에서 `Message`가 STRIP된다. 따라서 read API는 `GET /messages`를 노출하지 않고, 프론트의 `getMessages`/`loadMessages`/`ChannelMessage`/`subscribe`의 `loadMessages()` 호출을 **전부 제거**한다. 활동 피드가 필요하면 별도 테이블 없이 `get_graph`가 이미 반환하는 노드의 `updated_at`(§1 신규 컬럼) 기반 최근 변경 목록으로 클라이언트에서 파생한다.
- **모든 write는 대화로**: HITL 전용 리뷰 게이트가 없으므로(plan §3.3) 뷰어에는 승인/수정요청/인수 버튼이 없다. 상태 변경은 CLI 대화 + 훅이 만들고, 뷰어는 결과만 비춘다.
- **오프라인 스위치 폐기**: v3는 `VITE_API_BASE` 미설정 시 `MockApiClient`(브라우저 내 executor/lifecycle 시뮬레이터)로 폴백한다. 읽기 전용 뷰어는 실행을 시뮬레이션하면 안 되므로 `MockApiClient`(+ `fixtures.ts`)를 **삭제**하고, 개발/오프라인용으로는 정적 픽스처를 반환하는 `StaticApiClient`(READ 메서드만 구현)로 대체한다.

### 뷰어가 치는 읽기 API

새 Postgres 앞에 **얇은 FastAPI(`read_api` 패키지, 그래프 read 전용)**를 둔다. MCP 서버와 **같은 서비스 계층**(`brain_core/store.py`의 순수 read 함수)을 직접 호출하고 HTTP 홉만 웹용으로 노출한다. v3 라우트 형태(`/projects/{pid}/*`)를 유지해 `HttpApiClient.url()`을 그대로 쓴다.

| 메서드·경로 | 서비스 함수 (v3 재사용) | 반환 | 프론트 소비처 |
|---|---|---|---|
| `GET /projects` | `store.list_projects(db)` | `[{projectId,title,description,tickets,...}]` | `ProjectsHome` (포트폴리오) |
| `GET /projects/{pid}/graph` | `store.get_graph(db, pid)` | `{nodes:[{id,kind,label,status,data}], edges:[{id,from,to,kind}]}` | `useStore.load()` → 지도·보드 |
| `GET /projects/{pid}/tasks/{id}` | `store.step_detail(db, pid, id)` | `{node, diff:[{path,patch}], decision, acceptance, createdNodeIds, createdEdgeIds}` | `useStepDetail` → `DiffView` |
| `GET /projects/{pid}/nodes/{id}/owning-path` | `store.owning_path(db, pid, id)` | `[nodeId,...]` (자식→루트) | 브레드크럼·하이라이트 |

- **엔드포인트만 읽기**: 위 4개 모두 순수 GET. v3의 `store.py` read 함수(`get_graph`/`list_projects`/`step_detail`/`owning_path`/`neighbors`)는 executor 결합이 없어 그대로 리프트된다. lifecycle 결합 함수(`next_ticket`/`review_step`/`approve_plan`/`reconcile_stale_execution`)는 read API에 노출하지 않는다.
- **DB 파생 ETag/조건부 GET**: **핵심 — v3의 인-프로세스 `after_flush`/`after_commit` 리비전 카운터는 리프트하지 않는다.** 이 설계에서 WRITE는 MCP 서버 프로세스와 `brain` CLI 프로세스에서 일어나고 ETag를 서빙하는 `read_api`는 **별도 프로세스**다 — 인-메모리 카운터는 자기 프로세스의 쓰기만 보므로 외부 write가 ETag를 무효화하지 못하고 `/graph`가 영원히 304를 반환한다(FR8 붕괴). 대신 ETag를 **DB 측 값**에서 유도한다: `read_api/revision.py`가 `GET /graph` 쿼리 내에서 `project_id`별 `(max(nodes.updated_at), count(*))`(또는 max(updated_at)의 해시)를 계산해 ETag로 싣는다. 모든 writer 프로세스가 공유하는 `nodes.updated_at`(§1, `trg_nodes_updated_at`로 갱신)이 단일 진실원이므로 어느 프로세스의 write든 다음 폴링에서 ETag가 바뀐다. `HttpApiClient.getGraph`는 `If-None-Match`로 요청하고 304면 `lastGraph`를 재사용한다. CORS는 `ETag`를 `expose_headers`로 노출해야 한다.
- **`getStepDetail`이 최대 read 페이로드**: diff(`DiffBlob{path,patch}`)·acceptance·decision·created 슬라이스를 담는다. Phase 2에서 리프트한 `diff_ingest.apply_diff(source_id=…)`(v3 `apply_step_diff`에서 개명)가 심은 `code`/`test` 노드와 `touches`/`tested_by` 엣지가 이 뷰의 원천이다.

### 스키마 차이 흡수 (v3 도메인 ↔ 새 스키마)

새 스키마(§1)는 v3와 컬럼/어휘가 다르다 — read API 직렬화 계층에서 **호환 매핑**해 프론트 변경을 최소화한다.

| v3 프론트 기대 (`domain/graph.ts`) | 새 스키마 (`nodes` 컬럼) | 처리 |
|---|---|---|
| `GraphNode.label` | `nodes.title` (v3 `label` 개명) | `get_graph` 직렬화가 `label = title`로 매핑 (프론트는 `label` 계속 사용) |
| `NodeKind = objective\|ticket\|step\|code_region\|test\|decision` | `kind = project\|ticket\|task\|decision\|note\|code\|test` | 어휘 리맵: `objective→project`, `step→task`, `code_region→code`, 신규 `note`. `domain/graph.ts`의 `NodeKind` 유니온과 `ProjectMap`/`nodeTypes.tsx`/`TicketBoard`의 kind 분기를 신규 어휘로 갱신 |
| `Status = planning\|executing\|awaiting_review\|done\|blocked` | `backlog\|in_progress\|review\|done\|blocked` | `Status` 유니온·칸반 `COLUMNS`를 신규 라이프사이클로 교체(`planning→backlog`, `executing→in_progress`, `awaiting_review→review`). transient `executing` 제거 → 스피너/`nodeActivity` 결합 단순화 |
| `EdgeKind = has\|subdivides\|touches\|tested_by\|decided\|produced` | `has\|subdivides\|touches\|tested_by\|decided\|blocks` | `produced` 삭제, `blocks` 추가. `TicketBoard`의 blocked 표시는 `blocks` 엣지 기반으로 |
| `ticketOrder(n)`: `data.order` 또는 `-t{n}` id 접미사 | `nodes.ordering` (double precision 컬럼) | `get_graph`가 `data.order = ordering`을 실어주면 `ticketOrder` 셀렉터 무변경; 또는 `ordering`을 top-level로 올리고 셀렉터 갱신 |

- **티켓 표시 상태는 파생값**: 티켓 노드는 실제 `status`를 저장하지 않고(§1: 비-task 노드 status는 NULL, 자식에서 파생), 활성 티켓은 프로젝트 노드의 `data.active_ticket`으로 표시된다. `ticketDisplayStatus` 셀렉터는 자식 task 집계 + `data.active_ticket` 하이라이트로 계산하므로 read API는 별도 티켓 상태 필드를 만들 필요가 없다.

권장: **API 직렬화에서 `label`/`data.order`를 채워** 프론트 셀렉터(`orderedTickets`/`ticketOrder`/`ticketDisplayStatus`/`neighbors`)는 손대지 않고, 유니온 타입(`NodeKind`/`EdgeKind`/`Status`)과 kind 문자열 분기만 신규 어휘로 갱신한다. (NFR4: `nodes.id`/`edges.src`/`dst`는 길이 무제한 `text` — v3 교훈 유지.)

### 실시간 반영 (폴링, v3 그대로)

- `HttpApiClient.subscribe = setInterval(cb, 1500)`를 유지하되 `document.visibilityState==='visible'` 게이팅 + `visibilitychange` 리프레시를 그대로 쓴다(v3 주석의 "until SSE"는 이월). `useStore` 생성 시 `api.subscribe(() => { load(); })`로 그래프를 tick마다 재조회한다 — **`loadMessages()` 호출은 제거**(messages 테이블 폐기).
- `load()`의 오프라인 처리(그래프 JSON 비교로 참조 동일성 보존, fetch 실패 시 `online` 플래그만 내리고 마지막 그래프 유지)는 **그대로 리프트** — 견고한 라이브 뷰어에 필요. 304(If-None-Match 히트) 시에도 동일하게 `lastGraph` 참조를 보존한다.
- `loadAutonomy()`·`loadMessages()`는 삭제(autonomy·메시지 개념 폐기). `subscribe` 콜백에서 두 호출을 제거한다.
- SSE는 범위 밖. 폴링 + DB 파생 ETag만으로 v3와 동일한 실시간감을 준다.

### web/src 파일: 유지 vs 삭제

**유지 (읽기 표면 + 인프라)** — 나열 파일은 write 핸들러/알림(`notify()`)만 제거:

- `web/src/domain/graph.ts` (+ `graph.test.ts`) — 어휘 유니온만 신규 스키마(`project|ticket|task|decision|note|code|test` / `backlog|in_progress|review|done|blocked` / `has|subdivides|touches|tested_by|decided|blocks`)로 갱신, 셀렉터(`neighbors`/`orderedTickets`/`ticketDisplayStatus`/`nodeActivity`/`ticketOrder`/`nextTicketId`)는 유지
- `web/src/api/ApiClient.ts` — READ 절반만 남긴 인터페이스로 축소(`getGraph`/`getStepDetail`/`owningPath`/`listProjects`/`subscribe`; `getMessages` 제거)
- `web/src/api/dto.ts` — read DTO 유지(`StepDetail`/`DiffBlob`/`Acceptance`/`ProjectSummary`), write DTO 삭제(`ReviewAction`/`PlanProposal`/`ProjectProposal`/`SteerResult`/`ProjectAutonomy`/`TicketAutonomy`/`ModelsMap`/`EngineSpec`/`ModelAvailability`/`Rules`/`ProjectRules`/`ProjectModels`), `ChannelMessage` 삭제(messages 폐기)
- `web/src/api/http/HttpApiClient.ts` (+ `.test.ts` read 케이스) — `getGraph`(ETag/If-None-Match)·`getStepDetail`·`owningPath`·`listProjects`·`subscribe` 유지, POST/PUT/DELETE write 메서드 + `getMessages` + 각 `notify()` 삭제
- `web/src/store/useStore.ts` (+ `.test.ts`) — `load`/`subscribe`/선택 상태(`selectTicket`/`selectStep`/`setHighlightIds`/`focusNode`/`setMode`/`setPid`) 유지; `loadMessages`/`setAutonomy`/`loadAutonomy`/`editPlan`/`closePlan`/`openReview`/`closeReview`/`openInCockpit`(리뷰 진입) 삭제
- `web/src/store/lifecycle.ts` (+ `.test.ts`) — 클라이언트측 상태 파생 헬퍼면 유지(검증 필요); executor 시뮬레이션이면 삭제
- `web/src/components/map/ProjectMap.tsx`·`.css`·`nodeTypes.tsx` (+ `.test.tsx`) — 렌더 유지; `onNodeDragStop→api.saveLayout`(드래그 영속화), `editPlan`, `onNewGoal`, cockpit 진입 write 삭제
- `web/src/components/board/TicketBoard.tsx`·`.css` (+ `.test.tsx`) — 칸반 렌더 유지(`COLUMNS`를 `backlog/in_progress/review/done` + blocked로 교체); `openInCockpit`→리뷰 게이트 진입만 삭제
- `web/src/components/review/DiffView.tsx`·`review.css` (+ `.test.tsx`) — 순수 클라이언트 unified-diff 렌더, backend/write 무결합 → 그대로 유지
- `web/src/components/review/ReviewSummary.tsx` (+ `.test.tsx`)·`useStepDetail.ts` — 읽기 요약/훅 유지
- `web/src/components/ActivityBadge.tsx`·`.css` (+ `.test.tsx`) — 상태 뱃지(읽기)
- `web/src/components/legend/Legend.tsx`·`.css` — 범례(읽기)
- `web/src/components/Shell.tsx`·`.css` (+ `.test.tsx`) — 레이아웃 유지; cockpit/plan/channel/review 오버레이 마운트 배선 제거
- `web/src/components/Modal.tsx`·`.css`, `web/src/components/icons.tsx` — 범용
- `web/src/components/home/ProjectsHome.tsx`·`.css` (+ `.test.tsx`) — 포트폴리오 대시보드(읽기) 유지; 자식 write 컴포넌트(`ProjectInit`/`ProjectMetaEditor`) 마운트 제거
- `web/src/components/lane/TicketLane.tsx`·`.css` (+ `.test.tsx`) — 읽기 렌더로 유지(검증)
- `web/src/components/bugtrace/BugTrace.tsx`·`.css` (+ `.test.tsx`) — 인과 트레이스 읽기 뷰로 유지(검증)
- `web/src/App.tsx`·`main.tsx`, `web/src/design/tokens.css`, `web/src/test/setup.ts`, `web/src/vite-env.d.ts` — 유지; `App.tsx`에서 `/project/:pid/rules`·`/models` 라우트 삭제

**삭제 (쓰기 표면 + executor 시뮬레이션 + 거버넌스 + 메시지)**:

- `web/src/api/mock/MockApiClient.ts`·`.test.ts`·`fixtures.ts` — executor/lifecycle 시뮬레이터(`gateLater`/`classifyMock`/`sampleDiff`). 오프라인용은 read-only `StaticApiClient`로 대체
- `web/src/components/plan/PlanApproval.tsx`·`.css`·`.test.tsx` — `proposePlan`/`approvePlan`(플랜 편집·승인·실행 시작) write 표면
- `web/src/components/review/ReviewPane.tsx`·`.test.tsx` — 리뷰 게이트(`reviewStep` approve/changes/takeover). 읽기 diff는 `DiffView`+`ReviewSummary`가 이미 담당
- `web/src/components/AutonomyDial.tsx`·`.test.tsx`, `web/src/components/TicketAutonomyDial.tsx`·`.test.tsx` — autonomy 다이얼(`setProjectAutonomy`/`setTicketAutonomy`). 개념 폐기(plan strip)
- `web/src/components/channel/ChannelPanel.tsx`·`channel.css` (+ `.test.tsx`) — steer 컴포저(`api.steer`) + 메시지 리스트. **messages 테이블/`GET /messages`가 폐기되므로 backend 원천이 없다** → 전부 삭제. 라이브 활동 표시가 필요하면 `get_graph`의 노드 `updated_at`에서 파생하는 별도 경량 읽기 컴포넌트로 재작성(선택)
- `web/src/components/governance/*` — `ModelsPage`·`RulesPage`·`GovernanceLayout`·`governance.css` (+ 테스트). model-routing 거버넌스 폐기, 코딩 룰은 CLAUDE.md/스킬로 이동(plan §4 tech stack)
- `web/src/components/goal/GoalEntry.tsx`·`.css` — 신규 목표 입력(write)
- `web/src/components/home/ProjectInit.tsx`, `web/src/components/home/ProjectMetaEditor.tsx`·`.test.tsx` — 프로젝트 생성/메타 편집(write)
- `web/src/components/cockpit/Cockpit.tsx`·`.css`·`CockpitRail.tsx` — 리뷰 게이트/플랜 편집 진입점 호스트. 읽기 상세가 필요하면 `useStepDetail`+`DiffView` 기반 읽기 전용 상세 패널로 재작성(검증)

### 환경/설정 변경

- **`VITE_API_BASE`**: v3에선 미설정=Mock, 설정=Http 스위치였다. 뷰어에선 Mock 폴백을 없애므로 `VITE_API_BASE`는 **읽기 FastAPI(`read_api`) 주소**(예: 컨테이너 내 `/api` nginx 프록시, 또는 개발 시 `http://localhost:8000`)를 항상 가리키게 하고, 미설정 시 `StaticApiClient`(정적 픽스처)로만 폴백한다. 프로젝트 pid는 라우트(`/project/:pid`)에서 오므로 하드코딩 `'p1'` 제거.
- **`DATABASE_URL`**: 읽기 FastAPI는 새 시스템의 Postgres(`postgresql+psycopg://…` + `pgvector`)를 **쓰기 프로세스(MCP 서버·`brain` CLI)와 동일한** `DATABASE_URL`로 가리킨다(단일 소스, NFR1). v3의 sqlite in-memory 기본은 테스트 전용으로만 남긴다. `nodes.id`/`edges.src`/`dst`는 무제한 `text` 유지(NFR4).
- **배포 토폴로지 단순화**: v3의 `docker-compose.hostapi.yml`(claude-CLI executor 때문에 api를 호스트에서 구동)은 불필요 — 읽기 API에는 executor가 없으므로 **전(全) 컨테이너** `docker-compose.yml`(db 컨테이너 + 읽기 api 컨테이너 `:8000` + web nginx `/api` 프록시 `:8080`)로 회귀한다. UI는 `:8080`.
- **CORS**: 읽기 API는 `ETag`를 `expose_headers`로 노출(DB 파생 ETag 조건부 GET 폴링용). 읽기 전용이므로 write 메서드/자격증명 불필요.

### 검증 포인트 (구현 시 확인)

- `store/lifecycle.ts`, `lane/TicketLane.tsx`, `bugtrace/BugTrace.tsx`, `cockpit/Cockpit.tsx`가 write API를 호출하는지 grep으로 확정 후 유지/삭제 결정.
- `messages`/`getMessages`/`loadMessages`/`ChannelMessage` 잔존 참조를 grep으로 전수 제거(테이블 폐기 후 폴링 tick이 죽은 엔드포인트를 치면 매 1.5초 500).
- `get_graph` 직렬화가 신규 kind/status/`title→label`/`ordering→data.order`를 정확히 매핑하는지 스냅샷 테스트.
- `read_api/revision.py`의 ETag가 **DB `max(updated_at)`**에서 계산되는지, 그리고 **다른 프로세스**(MCP 도구 호출)로 노드를 write한 뒤 read API의 `/graph` ETag가 실제로 바뀌어 304→200 전이가 일어나는지 프로세스 간 통합 테스트로 검증.
- 삭제 후 `App.test.tsx`/`App.e2e.test.tsx`가 write 경로·메시지 경로를 참조하지 않도록 갱신(또는 읽기 전용 시나리오로 축소).

---

## 6. 단계별 빌드 계획 & 테스트

### 단계별 빌드 계획 & 테스트

> Phase 0→3. 각 Phase는 **범위 · 딜리버러블 · 의존 순서 · 검증 가능한 성공 기준 · 테스트 전략**으로 나눈다.
> 모든 딜리버러블은 v3 실제 심볼(파일/함수)을 lift/strip 하고, plan §5의 FR/NFR로 역추적한다.
> 공유 코어 패키지는 `brain_core`(FastAPI 비의존 데이터/RAG 계층), MCP 서버는 `mcp_server`(FastMCP),
> 훅 런처는 `brain` CLI(`brain_cli`), 읽기 API는 `read_api`로 통일한다.
> 세 writer/reader 프로세스(`mcp_server`·`brain_cli`·`read_api`)는 **같은 `DATABASE_URL`(단일 Postgres)** 과 **같은 pgvector collection `brain_memory`** 를 공유하며, 부트스트랩에서 세 프로세스가 **동일한 `DATABASE_URL`·collection을 해석하는지 assert**한다(단일 원본 위반 조기 검출, **NFR1**). 환경변수는 `BRAIN_` 접두사(`BRAIN_EMBEDDINGS`, `BRAIN_WIKI_ROOT`) + `DATABASE_URL`로 고정한다(§2 Phase-0 리네임).

### 공통 테스트 인프라 (Phase 전반)

- **Unit**: `pytest`(v3 `[dev]` extra) + 인메모리 SQLite. `api/app/db.py`의 `_make_engine`가 인메모리 시 `StaticPool`+`check_same_thread=False`로 커넥션을 공유하는 패턴을 그대로 lift. 임베딩은 `DeterministicEmbeddings`(오프라인·384d, `make_embeddings()`가 `BRAIN_EMBEDDINGS` 미설정 시 기본 선택) 사용 → GPU/모델 다운로드 없이 결정적.
- **CHECK/스키마 양-백엔드 동형화**: `nodes_kind_chk`/`nodes_status_chk`/`edges_kind_chk`를 Alembic DDL뿐 아니라 **ORM `__table_args__`의 `sa.CheckConstraint`로도 선언** → SQLite `create_all` 경로에도 CHECK가 재현된다. v3 교훈(memory: sqlite-vs-postgres-varchar)의 재발 방지: CHECK를 마이그레이션에만 두면 SQLite 단위 테스트에서 `INVALID_KIND`/`INVALID_STATUS` 거부가 no-op으로 green이 되어 계약이 미검증된다. Alembic DDL은 그 미러로 유지.
- **Integration**: `docker-compose.db.yml`(pgvector/pgvector:pg16) + `db/init/01-extensions.sql`(`CREATE EXTENSION vector`)로 실 Postgres. **NFR4 회귀는 반드시 Postgres에서 검증**한다 — `Node.id`/`Edge.id/src/dst`에 길이 캡을 걸면 SQLite는 무시하고 통과하지만 Postgres는 `cr:{path}`/합성 edge id에서 깨진다. "긴 id 인제스트" 테스트는 SQLite 통과를 신뢰하지 말고 Postgres 잡에 고정.
- **Postgres 전용 거동 명시**: `trg_nodes_updated_at`(plpgsql)와 `updated_at` 자동 갱신, plpgsql CHECK 위반 코드 경로는 **Postgres에서만** 존재한다. 이들은 Postgres 통합 잡에 고정하고, SQLite 단위 계층에서는 assert하지 않는다(silent no-op 방지). `updated_at`은 필요 시 ORM `onupdate`도 병행해 빠른 계층의 근사 일관성을 확보.
- **알려진 잡음 관리**: 비동기 테스트 flakiness(memory: async-test-flakiness, ~10–20%)는 executor/async 워커를 strip하므로 Phase 0 이후 대부분 소멸해야 한다. 잔존 flaky는 "공유 커넥션 SQLite" 특성이므로 **재실행 후 판단**(shared-cache "fix"는 크래시하므로 금지).
- **엔진 동등성 하니스**(Phase 1에서 신설, 이후 모든 Phase 재사용): `tests/engine_equiv/`. 동일 `brain` 스크립트에 **Claude 훅 payload**와 **Codex 훅 payload**를 각각 stdin으로 주입한다.
  - **동등 판정은 "정규화 후 구조 동일"** 로 정의(바이트 동일이 아님): 스냅샷을 비교 전에 휘발성 필드를 blank/제외한다 — `created_at`, `updated_at`, 커밋-SHA 파생값(`data.last_sha`, edge commit ref). 결정성을 위해 `GIT_AUTHOR_DATE`/`GIT_COMMITTER_DATE`와 author를 고정(SHA 결정화)하고 테스트 DB에서 `now()`/`trg_nodes_updated_at`을 동결 또는 주입 clock으로 대체. 비교는 `{id, project_id, kind, title, status, ordering, content, data-minus-volatile}`에 대해서만 equality. 제외 컬럼 목록을 `tests/engine_equiv/`에 명시.
  - **차단 결정 동등 + 실제 차단 검증**: `check-sync` BLOCK 케이스에서 판정이 의미 동일(포맷만 엔진별)임을 assert하되, DB 행 일치만으로 끝내지 않고 **Codex에서 Stop이 실제로 턴을 막는지**를 assert한다. Codex 훅 능력(이벤트명/matcher 문법, hook stdout이 모델에 주입되는 필드, Stop이 continuation을 강제하는 시그널)을 **capability probe**로 먼저 확인하고, 능력이 없으면 축소 동작을 명시적으로 기록한다(대칭 가정 금지, **FR10**).

---

### Phase 0 — 데이터 계층 분리 (foundation)

**범위**: v3의 데이터/RAG/diff 스파인을 FastAPI·executor·lifecycle 의존에서 떼어내 `brain_core` 독립 패키지로 만들고, plan §2.1 최종 스키마로 마이그레이션한다. 새 기능 없음 — 순수 리팩터 + 스키마 확정.

**딜리버러블 (의존 순서대로)**

1. **`brain_core` 패키지 스캐폴드**: `brain_core/{db.py, models.py, store.py, diff_ingest.py, git.py, memory.py, embeddings.py, promotion.py, ids.py, config.py, rules.py}`.
   - `db.py`: v3 `Base/_make_engine/SessionLocal/init_db/get_session` lift. **Strip** `make_checkpointer/_libpq_url/_PG_CONN`(LangGraph 체크포인터 — executor 전용). v3 `graph/revision.py`의 in-process `after_flush/after_commit` 카운터는 **strip**한다: 다중 프로세스 토폴로지에서 그 카운터는 자기 프로세스 쓰기만 보므로 `mcp_server`/`brain_cli`의 외부 쓰기를 놓쳐 `read_api` ETag가 영영 304가 된다. 대신 `read_api` ETag는 **DB 파생값**(`max(updated_at)` 또는 project별 count, `nodes.updated_at` 활용)을 GET 쿼리에서 계산해 모든 writer 프로세스가 공유하도록 한다(**FR8**).
   - `models.py`: CHECK 제약을 `__table_args__`에 선언(공통 인프라 참조).
2. **스키마 마이그레이션 (Alembic `0001_baseline_v3`→`0002_brain_schema`→`0003_embedding_indexes`)**: v3 `Node/Edge` → plan §2.1 `nodes/edges`.
   - `nodes`: `id text PK`(무제한), `project_id text NOT NULL`, `kind text`, `title text`(v3 `label` 리네임), `status text`, **신규 `ordering double precision`**(v3는 `data.order`/id suffix 의존 → 컬럼 승격), **신규 `content text`**(장문 원문/TOAST), `data jsonb`, **신규 `created_at/updated_at timestamptz DEFAULT now()`** + `trg_nodes_updated_at`.
   - 마이그레이션 안전: `SET NOT NULL` 전에 `UPDATE nodes SET data='{}'::jsonb WHERE data IS NULL` 백필(v3 `data`는 Python-side default라 DB NULL 가능), `settings.key`/`settings.value`도 `TYPE text`로 ALTER(NFR4 캡 잔존 방지).
   - 인덱스: `ix_nodes_project_kind_status`, `ix_nodes_data_gin`, `ix_nodes_content_fts(to_tsvector('simple', content))`, `ix_nodes_project_ordering`, `ix_edges_project/src/dst`, `ix_embedding_node_id(cmetadata->>'node_id')`, `ix_embedding_project`.
   - `edges`: `id/src/dst` 무제한 text 유지(**NFR4**).
   - **kind 재매핑**: `objective→project`, `step→task`, `code_region→code`. **edge**: `produced` 폐기 + `blocks` 신규. **status**: `planning→backlog`, `executing→in_progress`, `awaiting_review→review`(transient `executing` 제거 → crash-stuck 구조적 소멸).
3. **`store.py` 정제**: **Lift** `unique_slug`, `next_ticket_id`, `ticket_order`, `create_project`, `delete_project`, `list_projects`, `get_graph`, `neighbors`, `owning_path`. **Strip** `reconcile_stale_execution`, `next_ticket`, `review_step`/`_REVIEW_NEXT`, `approve_plan`/`_replace_step_children`/`_ensure_ticket_under_objective`(executor/lifecycle 상태기계). `create_project`의 하드코딩 `status='planning'` → `backlog`. `add_ticket`은 `add_task`의 기반으로 일반화(§Phase1).
4. **`diff_ingest.py` 정제**: `parse_diff`/`TouchedFile`/`_is_test_path`/`_TEST_RE`는 순수 → 그대로 lift. v3 심볼 `apply_step_diff(step_id, commit_sha)`를 **`apply_diff(source_id, commit_sha)`로 리네임**(`step_id→source_id`, 일반 source ref=task_id 또는 commit ref), 생성 노드 kind `code_region`→`code`. 멱등 합성 id(`cr:{path}`, `test:{path}`) 규칙 유지.
5. **`git.py`/`memory.py`/`embeddings.py`/`promotion.py`**: `diff_since`/`head_sha`/`diff_of_commit`/`EMPTY_TREE`/`_git` lift. `MemoryStore.index_text/retrieve/context_packet` lift, `index_decision`의 Node 결합은 일반 `index_record`로 재추상. `promote_project`는 Node 쿼리 strip, 마크다운 write+`index_text` 패턴만 유지.

**성공 기준 (검증 가능)**

- `brain_core`가 `fastapi`/`langgraph`/`langchain-anthropic`/`services.executor` 없이 import된다(`python -c "import brain_core"` + `pip check`, dep 그래프에 executor/lifecycle 모듈 0개).
- **스키마 왕복(데이터-빈 DB)**: `upgrade head → downgrade base → upgrade head`가 **DDL 드리프트 없이 동일 스키마**를 재현하고, `Base.metadata` 대비 Alembic autogenerate diff가 비어 있다(trigger·CHECK 포함). 데이터 왕복 무손실은 **목표 아님**(다운그레이드는 lossy — 롤백은 `pg_dump` 복원, §7.12).
- 기존 v3 store 테스트를 신 스키마로 포팅한 스위트가 SQLite+Postgres 양쪽 green.

**테스트 전략**

- Unit: `create_project`→`get_graph` 라운드트립, `ticket_order`/`next_ticket_id` 순서/충돌, `unique_slug` 충돌, `delete_project` 캐스케이드 카운트, `parse_diff` 결정적 정렬. **CHECK 거부**: `kind='bogus'`/`status='foo'`/edge `kind='produced'` insert가 예외(ORM `CheckConstraint` 덕에 SQLite에서도) — 최소 1부는 Postgres 잡에 고정.
- Integration (Postgres, **마이그레이션 자체 검증**, issue 33): (1) `0001_baseline_v3` 적용, (2) 모든 재매핑 대상을 덮는 legacy 행 seed — `kind∈{objective,step,code_region}`, `status∈{planning,executing,awaiting_review}`, `label` 채움, edge `kind='produced'`, `data IS NULL` 행, `cr:{deep/long/path}` (>64자) id, (3) `upgrade head`, (4) assert: `SELECT DISTINCT kind ⊆ 7-enum` & `status ⊆ 5-enum`(잔존 legacy 0), orphan-edge=0, `nodes.id` **집합**이 pre/post 동일, `produced` edge 소멸, `data IS NULL` 행이 `'{}'`로 백필, autogenerate diff 없음.
- Integration: **긴 경로 diff 인제스트 idempotency**(같은 diff 재적용 = DB no-op, 동일 `createdNodeIds/createdEdgeIds`)를 **Postgres에서** — NFR4 가드. `updated_at` 트리거: 노드 UPDATE 후 `updated_at` 전진 & `created_at` 불변 assert(Postgres 전용).

---

### Phase 1 — 최소 증명 (커밋→자동기록 + 미기록 차단, **엔진 동등**) ← 착수 지점

**범위**: rough-3 §D 재정의판. 한 사이클을 결정적으로 강제하고, **같은 스크립트를 Claude/Codex 양쪽에 등록해 동일 동작**까지 Phase 1 범위에 포함. RAG 주입·웹 뷰·md export는 Phase 2+.

**딜리버러블 (의존 순서대로)**

1. **MCP 서버 최소 도구 (`mcp_server`, FastMCP, `mcp = FastMCP("agent-brain")`)**: `ensure_project(path|remote)`(cwd git remote/경로 auto-감지 → 없으면 `create_project`), `create_ticket(project, title, intent, branch?)`(신규 `ticket` 노드 + `data.branch` 저장 + `has` edge; `add_ticket` 일반화), `add_task(ticket, title, intent?, acceptance?)`(신규 `task` 노드 + `has` edge, `ordering=max+1`), `set_task_status(task, status)`(status∈`{backlog,in_progress,review,done,blocked}`), `set_active_ticket(ticket)`(활성 프로젝트 노드 `data.active_ticket` 기록), `remember(project, text, kind='decision', refs?)`(`content` 저장 + `index_record`/`index_text` 인덱싱), `recall(query, project?, k=5)`(`retrieve`; dangling node_id 히트는 드롭). 모든 쓰기는 Postgres + (지식이면) 즉시 재인덱싱(**NFR2**).
   - **재인덱싱 계약(NFR2)**: 노드-단위 재인덱싱은 **delete-then-reinsert** — `DELETE FROM langchain_pg_embedding WHERE cmetadata->>'node_id'=:id`(`ix_embedding_node_id`) 후 `index_text`(안정 chunk id `{node_id}:{i}`). 안정 id UPSERT만으로는 내용이 줄었을 때 상위 인덱스 잔여 chunk가 남아 stale recall을 유발하므로 delete 단계 필수. 임베딩 쓰기는 **그래프 트랜잭션 commit 이후** 실행(langchain PGVector가 별도 커넥션/트랜잭션이라 인라인 시 db 롤백에도 orphan vector 잔존). 실패 시 `data.reindex_pending` 마킹 + 재조정(reconcile) 패스가 (a) node 없는 embedding 삭제, (b) content 있는데 chunk 0인 node 재인덱싱을 idempotent하게 처리.
2. **`brain` CLI (`brain_cli`, Typer)**: 얇은 런처.
   - `brain record-commit`: stdin 훅 payload에서 `cwd`/커밋 파싱 → **`repo.diff_of_commit(cwd, head)`를 1급 경로로 사용**(부모 대비 = `HEAD^`, 실제 root commit만 `EMPTY_TREE` fallback). base=`EMPTY_TREE`/None을 기본으로 쓰면 기존 레포의 첫 태스크가 전체 트리를 `cr:{path}`로 오링크하므로 금지 → 활성 티켓(활성 티켓 오버라이드 > 브랜치 앵커) 판정/보정 → `apply_diff(source_id=task, commit_sha=head)` → 대응 태스크 생성/매핑(제목=커밋 메시지 or 활성 태스크) + `set_task_status(done)`. 기록 후 새 HEAD를 `data.last_sha`로 저장. 티켓을 못 정하면 no-op이 아니라 가시적 경고 + `check-sync` 플래그(main 커밋 누락 방지).
   - `brain check-sync --engine claude|codex`: 이번 턴에 워킹트리 변경/커밋이 있는데 **대응 태스크가 없으면** 차단. 판정 로직 공유, **출력만 엔진별**: Claude=`exit 2`+stderr, Codex=force-continue 구조화 JSON. 워킹트리 dirty는 턴-시작 스냅샷 대비 delta만 카운트(사전-dirty/untracked 오탐 방지).
   - `brain recall <prompt>`: Phase 2 주입용 조기 배선(도구 재사용).
3. **훅 세트 (엔진-중립 런처)**: `PostToolUse`(Bash `git commit` 매칭 → `brain record-commit`) + `Stop`(→ `brain check-sync --engine ...`). 런처는 `.brain/hooks/*.sh`(§4 정본 경로).
4. **등록 스캐폴드**: Claude `.claude/settings.json` hooks + Codex `hooks.json`/`[hooks]` **양쪽**을 같은 런처로 가리키게 설치(스크립트는 얇게 고정 → Codex 재신뢰 빈도 최소화).
5. **앵커 규칙**: 티켓 생성 시 `data.branch=<branch>`, 브랜치↔티켓 1:1. 판정 순서 = **활성 티켓 명시(`data.active_ticket`) > 브랜치 추론**. main/master는 티켓 없이 대화 허용. **detached HEAD**(`git symbolic-ref -q HEAD` 실패 또는 abbrev-ref=='HEAD': rebase/bisect/CI checkout)는 main처럼 취급 → 브랜치로 티켓 추론하지 않고 branch-missing 규칙으로 차단하지 않음(오버라이드는 `set_active_ticket`).
6. **`project-tracker` 스킬(의도만)**: recall→remember→add_task 가이드(강제는 훅, **NFR3**).

**성공 기준 (rough-3 §D)**

- (a) Claude에서 브랜치 생성 후 `git commit` → 대응 task가 DB에 자동 기록되고 code/test 노드 링크 생성. 편집했는데 미기록이면 `Stop`이 턴 종료 차단.
- (b) **동일 스크립트를 Codex에 등록**해도 (a)와 동일 DB 결과 + 동일 차단 결정(포맷만 상이) — **FR10 엔진 동등성**.

**테스트 전략**

- Unit: `record-commit` 파서(커밋 커맨드 매칭, base=`diff_of_commit` 산출, 활성 티켓 오버라이드), `check-sync` 판정 진리표(편집O/기록O=통과, 편집O/기록X=차단, 편집X=통과, 브랜치 티켓 없음=차단, detached HEAD=통과). **status CHECK 가드**: `set_task_status`가 쓸 수 있는 `TASK_STATUS` 전 값을 파라미터라이즈해 `nodes_status_chk` 만족 assert — out-of-CHECK 값이 SQLite green으로 위장 못하게 최소 1부 Postgres 고정.
- Integration: 임시 git 레포(기존 파일 다수)에서 실제 브랜치 생성→커밋→`record-commit`→`get_graph`로 task=done+`touches`/`tested_by` edge 확인. **첫 커밋이 전체 트리를 링크하지 않음**(부모 대비 diff만) assert. 멱등: 같은 커밋 훅 2회 = 단일 기록.
- **엔진 동등성 (핵심)**: `tests/engine_equiv/`가 동일 커밋 시나리오를 Claude/Codex payload로 각각 구동 → **정규화(휘발성 컬럼·SHA 제외) 후** nodes/edges 스냅샷 동일 assert. `check-sync` BLOCK 케이스에서 Claude(exit 2/stderr)와 Codex(구조화 JSON continuation)가 **출력은 다르되 판정 동일**, 그리고 **Codex에서 실제로 Stop이 차단**됨을 assert(DB 행 일치만으로 통과 금지, Codex capability probe 선행).

---

### Phase 2 — 지식 주입 + 읽기 전용 뷰

**범위**: 매 턴 RAG 자동 주입(부팅+recall)과, 같은 그래프를 read-only로 실시간 반영하는 웹 뷰.

**딜리버러블 (의존 순서대로)**

1. **`UserPromptSubmit` 훅 → `brain recall`**: 프롬프트를 `recall`로 semantic search → top-k 결정/노트를 `additionalContext`로 stdout 주입(양 엔진 공통). `MemoryStore.context_packet`(마크다운 블록, `text[:280]` 트렁케이션) 재사용. **FR6**.
2. **`SessionStart` 훅 → `brain session-context`**: cwd/remote로 `ensure_project` → 활성 브랜치=티켓 → 그 티켓 열린 태스크 + 최근 결정 N건 주입. **FR7**.
3. **실 임베딩 경로 활성화**: `BRAIN_EMBEDDINGS=huggingface` → `all-MiniLM-L6-v2`(384d, 로컬 RTX 3060 Ti) + `_make_store`가 `DATABASE_URL.startswith('postgres')` AND huggingface일 때 PGVector(`collection_name='brain_memory'`, use_jsonb) 선택. `_LazyMemory`로 첫 사용 시 지연 로드. **NFR5**.
4. **읽기 전용 웹 뷰**: v3 React 프론트를 lift하되 **write seam strip**. `ApiClient`의 READ 절반(`getGraph`, `getStepDetail`, `owningPath`, `listProjects`, `subscribe`=1.5s 폴링+visibility 게이팅)만 유지. **`getGraph`의 조건부 GET ETag는 in-process 카운터가 아니라 `read_api`가 project별 `max(updated_at)`(또는 count)를 DB에서 계산해 발급** → MCP/CLI 외부 쓰기도 무효화되어 보드가 실시간 반영(**FR8**). WRITE(`proposePlan/approvePlan/reviewStep/steer/setAutonomy/saveLayout`) 및 `MockApiClient`의 executor 시뮬 제거, `StaticApiClient`(read-only fixture)로 대체. **messages 테이블은 드롭(§1)** 되므로 `getMessages`/`loadMessages`/`ChannelMessage`/`GET /messages`는 제거하고 폴링은 `getGraph` ETag만 구독. `domain/graph.ts`(NodeKind/EdgeKind/Status를 신 어휘 `project|ticket|task|decision|note|code|test` / `has|subdivides|touches|tested_by|decided|blocks` / `backlog|in_progress|review|done|blocked`로) + `ProjectMap`/`TicketBoard`/`DiffView` 렌더 유지. 얇은 `read_api`(그래프 read)로 급전.
5. **`get_ticket`/`get_graph` MCP read 도구**(뷰/스킬 공용, 웹과 동일 소스).

**성공 기준**

- 새 세션 진입 시 활성 프로젝트/티켓/열린 태스크/최근 결정이 모델 컨텍스트에 실제 주입(양 엔진).
- 임의 프롬프트에 관련 top-k 결정이 자동 주입되고, `remember` 직후 즉시 `recall`로 회수(재인덱싱 지연 0, **NFR2**).
- 웹 보드가 커밋/`set_task_status` 후 1.5s 폴링 내 반영(외부 프로세스 쓰기 포함), write 버튼 부재(읽기 전용).

**테스트 전략**

- Unit: `context_packet` 포맷, `session-context` 페이로드 구성(활성 티켓 선택, 최근 결정 정렬).
- Integration: **ETag 다중 프로세스 무효화** — `mcp_server`/`brain_cli`로 쓴 뒤 `read_api` `getGraph`가 새 ETag를 반환(304 아님) assert. **Korean-embedding NaN 회귀**(memory: e2e-user-flow-findings) — 한국어 `remember`→`recall`이 500 없이 반환. `retrieve`가 `ValueError('NaN values found')`를 `[]`로 흡수하는지, `DeterministicEmbeddings`가 `\w`(Unicode) 토큰으로 CJK 전-영벡터를 피하는지 assert. **재인덱싱 축소 케이스**: 긴 내용→짧은 내용 `remember` 재실행 후 stale trailing chunk(`{node_id}:{i}`)가 남지 않음(delete-then-reinsert) assert. PGVector width 384d 두 백엔드 동일.
- 프론트: vitest 렌더 스냅샷(read seam만). d3-drag "unhandled" 3건은 pre-existing React Flow+jsdom teardown 잡음(memory: frontend-test-noise)이므로 회귀로 오판 금지.
- 엔진 동등성: `session-context`/`recall` 주입 텍스트가 Claude/Codex payload에서 동일 컨텐츠 생성(주입 채널명만 상이).

---

### Phase 3 — 마감/확장 (export · 우선순위/의존 · 멀티프로젝트)

**범위**: 이식성/포트폴리오 층. (rough-3에서 "Codex 래퍼"는 **삭제** → Codex는 Phase 1 1급.)

**딜리버러블**

1. **md 단방향 export (on-write)**: `brain sync-md` = `promote_project` 패턴(YAML frontmatter + 본문 write → `index_text`)을 노드 1개 갱신으로. `remember`/`record-commit`(decision 추출) 쓰기 경로에서 해당 노드만 `$BRAIN_WIKI_ROOT/.../decisions/*.md` 덮어쓰기. `_wiki_dir`(`BRAIN_WIKI_ROOT`) 미설정 시 no-op(실 vault 오염 방지). Obsidian은 읽기 미러(손편집 미반영). **FR9/NFR7**.
2. **우선순위/의존**: `reprioritize(ticket, before?)` = `ordering` 컬럼 값만 조정(재정렬=값 변경). `block_task(task, reason)`/`unblock_task(task)` = status `blocked` + `data.reason` + `blocks` edge. **FR2/FR3**.
3. **멀티프로젝트 auto-감지 강화**: `list_projects`(project당 요약행) = 포트폴리오 대시보드. `ensure_project`가 여러 레포 cwd/remote를 안정적으로 구분. **FR1**.
4. **선택: `PreToolUse` 편집 가드(엄격 모드)**: Claude `Edit`/`Write`, Codex `apply_patch` → 활성 브랜치에 티켓 없으면 deny. 기본 off(**NFR6** escape hatch 보존).
5. **`link_code`/`link_test` MCP 도구**: 훅 자동 링크의 수동 보정 경로(`Node(id='cr:{path}'|'test:{path}', kind='code'|'test', title=path)`).

**성공 기준**

- `remember` 시 대응 md 파일 1개가 즉시 갱신되고 `pg_dump`+md로 전체 이식 가능(**NFR7**).
- `reprioritize`가 재조회 시 백로그 순서 반영, `block_task`→`unblock_task` 왕복이 status/edge 복원.
- 두 레포를 오가며 각 cwd에서 올바른 프로젝트 auto-감지.

**테스트 전략**

- Unit: `sync-md` frontmatter/경로 해석(`_wiki_dir` None→skip), `ordering` 정렬, `block/unblock` 전이.
- Integration: export→`pg_dump` 후 빈 DB 복원→그래프 동일 확인. 멀티프로젝트 격리(project_id 스코프 누수 없음).
- 엔진 동등성: 엄격 모드 편집 가드 deny가 Claude/Codex 동일 판정(포맷만 상이, Codex 차단 실제 발생 assert).

---

### 리스크 & 완화 (rough-3 §A)

| # | 리스크 | 완화 | Phase |
|---|---|---|---|
| A1 | 에이전트가 훅 밖 경로(직접 파일 조작)로 우회 → 기록 누락 | **감지-등급 수용**(샌드박스 아님). `Stop`의 `check-sync`가 "워킹트리 변경/커밋 있는데 미기록"이면 차단. 완전 봉쇄 래퍼는 안 씀(이월). | 1 |
| A2 | 커밋≠태스크 경계(1커밋 다중 태스크) | **"1 태스크=1 커밋" 컨벤션 + 활성 태스크 힌트** 매핑, 애매하면 커밋 메시지를 새 태스크 제목으로. 정확한 자동 분해는 이월. | 1 |
| A3 | 브랜치=티켓 한계(main 직접작업/동시 티켓/detached HEAD) | `set_active_ticket` 오버라이드, 판정 순서 "활성 티켓 > 브랜치 추론". main/detached는 대화/기획 허용, 편집은 엄격 모드에서만 차단. | 1/3 |
| A4 | Obsidian 손편집 미반영 | **진짜 읽기 전용 수용**(단방향 export). files-first 폴백 폐기. 편집은 항상 에이전트/앱→Postgres. | 3 |
| A5 | Codex 훅 신뢰/차단 포맷·능력 상이 | 얇은 런처(로직은 `brain` 바이너리)로 재신뢰 최소화. `check-sync --engine`가 엔진별 출력 어댑트, 판정 공유. **Codex 능력 probe로 Stop 차단·context 주입 검증**, 결핍 시 축소 동작 문서화. | 1 |
| A6 | DB 다운·훅 오발이 턴을 완전히 가둠 | **escape hatch(NFR6)**: 훅 off 경로/우회 확보, check-sync 실패 시 안전 통과 fallback. | 1 |

### 의도적 이월 (rough-3 §D)

- **한 커밋 다중 태스크 자동 분해**: 당분간 컨벤션+힌트만. 정밀 diff→다중 태스크 매핑은 미착수.
- **훅 없는 엔진용 래퍼(Agent SDK)**: 순수 API 루프/타 에이전트 전용 폴백으로 격하. Claude/Codex는 네이티브 훅이 있어 불요.

### FR/NFR ↔ 딜리버러블 역추적

| 요구 | 충족 딜리버러블 (Phase) |
|---|---|
| **FR1** 프로젝트 auto-감지 | `ensure_project`(P1), 멀티프로젝트 강화(P3) |
| **FR2** 티켓 CRUD + branch 앵커 + `set_active_ticket` + 우선순위 | `create_ticket`/`set_active_ticket`(P1), `reprioritize`(P3) |
| **FR3** 태스크 CRUD + 라이프사이클 + block/unblock | `add_task`/`set_task_status`(P1), `block/unblock_task`(P3) |
| **FR4** 커밋→자동 기록 + 코드/테스트 링크 | `record-commit`+`apply_diff`(P1) |
| **FR5** 미기록 턴 종료 차단 | `Stop`+`check-sync`(P1) |
| **FR6** remember/recall + UserPromptSubmit 주입 | `remember`/`recall`(P1), `UserPromptSubmit`(P2) |
| **FR7** SessionStart 부팅 컨텍스트 | `brain session-context`(P2) |
| **FR8** 읽기 전용 웹 뷰 실시간 | read-only 프론트 lift + DB 파생 ETag(P2) |
| **FR9** md 단방향 export | `sync-md`(P3) |
| **FR10** 엔진 동등성 | 엔진-중립 런처 + 양쪽 등록 + engine_equiv 하니스(P1, 전 Phase 유지) |
| **NFR1** Postgres 단일 원본 | Phase 0 스키마 + 공유 `DATABASE_URL`/`brain_memory` 부트스트랩 assert, md/벡터=파생 |
| **NFR2** 쓰기-시 즉시 재인덱싱 | `remember`/`record-commit`의 delete-then-reinsert `index_text`(커밋 후, 재조정 패스)(P1) |
| **NFR3** 강제=훅, 스킬=의도 | 훅 세트 vs `project-tracker`(P1) |
| **NFR4** id/ref 길이 제한 금지 | 무제한 text 컬럼 + Postgres idempotency 테스트(P0) |
| **NFR5** 임베딩 로컬·오프라인·무료 | `make_embeddings`(huggingface/deterministic)(P0/P2) |
| **NFR6** escape hatch | 훅 off 경로/편집 가드 기본 off(P1/P3) |
| **NFR7** 락인 없음 | `pg_dump`+md export(P3) |

Full revised section returned above. Key file paths referenced for implementers: `/home/kay/agent-system-v3` codebase, with v3 lift sources `api/app/db.py`, `api/app/graph/store.py`, `api/app/graph/diff_ingest.py`, `api/app/git/repo.py`, `api/app/services/memory.py`, `api/app/services/promotion.py` → `brain_core/*`.

---

## 부록 A. 열린 질문 / 이월

- edges.produced 간선의 실제 처리: 삭제 vs has로 접기 — v3 데이터에 produced 간선이 얼마나 있고 무엇을 참조하는지 확인 필요(step→생성물 링크로 추정).
- id 재작성 금지 원칙과 신규 '{project}:{kind}:{n}' 규약의 공존: v3 기존 id(slug, slug-{n}, {tid}-s{n})와 신규 규약이 한 DB에 섞이는데, ordering 백필의 '-{n}' 접미사 파싱이 신규 규약 콜론 id와 충돌하지 않는지(콜론 id에는 -{n} 없음) 확인.
- langchain-postgres 테이블명/스키마가 라이브러리 버전에 따라 달라질 수 있어(관리형) 0003 인덱스 리비전은 테이블 존재를 조건부로 검사해야 함 — 첫 memory 사용 전에는 테이블이 없음(_LazyMemory).
- note kind의 정확한 도입 시점: v3에는 note가 없어 이관 데이터는 전무 — Phase 2 remember(kind='note') 도입 전까지 CHECK만 존재하고 실데이터 없음(확인).
- settings(전역 config) 유지가 확정인지 — 거버넌스 Rules 절반(get_global_rules/_seed_coding_rules)만 남기고 model-routing은 폐기하므로 settings 스키마 자체는 그대로지만 저장 키 집합이 축소됨(어느 키를 남길지 governance 절과 정합 필요).
- MCP get_graph/get_ticket 읽기를 MCP 도구로만 노출할지, 별도 read_api(FastAPI GET)까지 둘지 — 웹 뷰어가 MCP를 직접 못 부르면 read_api가 필요(현재 표에서는 read_api 존치로 가정)
- web/src의 상세 컴포넌트(TicketLane/Cockpit/BugTrace/Legend/governance/home)는 recon에서 깊이 안 읽힘 — 읽기 전용 뷰어에서 유지/삭제 판정 미확정
- graph/revision.py(ETag 리비전) 리스너를 read_api에 둘지 brain_core/db.py 이벤트로 둘지 — Setting에 project_id 없어 리비전 추적 제외되는 v3 동작 유지 여부
- Message/채널 read-only 목록을 웹에 남길지 완전 삭제할지(F 유저플로우에 채널 없음 → 삭제 기본 가정)
- commit_all을 브랜치=티켓 seed init 용도로 남길지 완전 삭제할지
- 티켓 상태 enum(TICKET_STATUS)의 정확한 집합 — task 라이프사이클(backlog/in_progress/review/done/blocked)과 별개로 티켓은 {backlog,active,done}로 단순화 제안했으나 스키마 절에서 확정 필요
- set_active_ticket 저장 위치: project 노드 data.active_ticket vs 전역 Setting — 멀티 브랜치 동시작업 시 세션별 활성 티켓이 필요하면 Setting/세션 스코프 재검토
- link_code/link_test의 노드 kind를 새 어휘 'code'/'test'로 둘지 v3 'code_region'/'test' 유지할지 — get_graph 뷰·diff_ingest와 일관성 위해 어휘 절에서 고정
- reprioritize의 ordering 컬럼(double precision) vs data.order jsonb 이중 저장 — 신 스키마는 ordering 컬럼을 두므로 ticket_order 읽기 경로를 컬럼 우선으로 패치할지
- get_graph/get_ticket이 project_id 미존재 시 빈 결과 vs PROJECT_NOT_FOUND 에러 — 조회 도구의 관용도(빈 반환) 정책 통일 필요
- Codex 훅 JSON 스키마의 정확한 필드명(입력 stdin 키, Stop force-continuation JSON의 정확한 shape, PostToolUse matcher 문법)은 braindump가 인용한 OpenAI Codex 공식 문서에서 최종 확정 필요 — 여기서는 Claude 스키마와 1:1 동등이라는 rough-3 §B 전제로 서술.
- check-sync 세션 원장을 파일(.git/brain/turn-<session_id>.json)로 둘지 Postgres 테이블(turn_ledger)로 둘지 — 파일은 스키마 무변경/레포 로컬 장점, DB는 크로스-엔진 세션 추적 장점. 상세 스키마 문서와 합의 필요.
- v3 apply_step_diff의 step_id 인자를 task_id로 rename하는 것이 시그니처 변경(호출부 없음이라 안전)인지, 아니면 wrapper로 감쌀지 — 데이터계층 분리(Phase 0) 문서와 정합 필요.
- '이번 턴 태스크 생성/전이' 판정에서 review 컬럼으로 세운 태스크를 정합으로 볼지(사람 확인 대기 = 미기록 아님) 확정 필요.
- 한 커밋에 여러 태스크가 섞였을 때 record-commit의 태스크 분해는 의도적으로 이월(컨벤션+활성태스크 힌트만) — 자동 분해 알고리즘은 범위 밖(plan §5.3).
- sync-md를 record-commit이 항상 on-write로 부를지, remember 경로에서만 부를지(커밋마다 md 쓰면 소음 가능) 정책 확정 필요.
- 읽기 API를 별도 FastAPI로 둘지, MCP 서버가 read 도구(get_graph/list_tickets)를 동시에 노출해 웹이 그걸 치게 할지 — plan §4는 둘 다 열어둠. 얇은 FastAPI가 v3 HttpApiClient와 호환되어 프론트 변경이 가장 적음.
- store/lifecycle.ts, lane/TicketLane.tsx, bugtrace/BugTrace.tsx, cockpit/Cockpit.tsx의 정확한 write 결합 여부는 소스 grep으로 확정 필요(현 recon은 미열람).
- 코딩 룰 표시를 위해 governance RulesPage의 읽기 전용 버전을 남길지, 완전히 CLAUDE.md/스킬로 옮기고 UI에서 제거할지.
- 읽기 전용 활동 피드(Message/커밋·결정 스트림)를 유지할지 — channel steer는 삭제하되 append-only 메시지 리스트는 읽기 가치가 있음.
- 실시간을 폴링으로 유지 vs Phase 후반 SSE 도입 시점(v3 주석의 'until SSE (Plan 3)' 이월).
- get_graph 직렬화에서 label/ordering 호환 매핑(API측) vs domain/graph.ts 셀렉터 갱신(프론트측) 중 어느 쪽을 표준으로 둘지.
- 신 패키지/컬렉션 네이밍: v3 잔재인 ASV3_ 접두사와 collection_name='asv3_memory'를 그대로 둘지, brain_ 접두사로 리브랜딩할지 (마이그레이션 비용 vs 일관성).
- record-commit의 'base'(마지막 기록 HEAD) 저장 위치: 티켓 노드 data.lastSha vs 별도 Setting/커서 테이블 — 동시 브랜치/멀티프로젝트에서의 정확도.
- Codex Stop 훅의 정확한 force-continue JSON 스키마 확정 필요(rough-3는 개념만); check-sync --engine codex 출력 계약을 실제 Codex 문서로 고정해야 engine_equiv 골든을 못박을 수 있음.
- 웹 뷰 급전 방식 최종 선택: 얇은 read-only FastAPI(그래프 read) vs MCP read 도구 경유 — 프론트 ApiClient READ seam이 어느 트랜스포트에 바인딩되는지.
- acceptance/intent 등 유연 메타를 data jsonb에 둘지 별도 컬럼화할지의 경계(질의 대상 여부) 재확인 — plan은 원칙만 제시.
