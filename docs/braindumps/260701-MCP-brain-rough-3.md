---
title: MCP-based Agent Brain — resolutions 3 (rough-2 열린 이슈 확정)
date: 2026-07-01
status: rough draft 3 (resolutions)
builds_on: 260701-MCP-brain-rough-2.md
---

# MCP Agent Brain — Design #3 (rough-2 §10 미해결 이슈 확정)

> rough-2 §10의 "리스크 & 미해결" 5개에 대한 결정을 확정한다.
> 핵심 변화는 **#5(Codex 훅)** — 사실 확인 결과 Codex CLI가 Claude Code와 거의 동일한
> 라이프사이클 훅 표면을 네이티브로 가져, Codex를 **Phase 1부터 1급**으로 올린다(래퍼 불필요).

---

## A. rough-2 §10 → 확정된 결정

| # | rough-2 미해결 | 확정 결정 | 메커니즘 |
|---|---|---|---|
| 1 | 에이전트가 훅 밖 경로로 우회 → 기록 누락 | **감지로 보완(권고안 채택). 완전 봉쇄 래퍼는 안 씀.** | `Stop` 훅 `check-sync`: 이번 턴에 워킹트리 변경/커밋이 있는데 대응 태스크 없으면 → 턴 종료 차단. PreToolUse 편집 가드는 선택(엄격 모드)로만. |
| 2 | 커밋≠태스크 경계(한 커밋에 여러 태스크) | **권고안대로.** | "1 태스크 = 1 커밋" 컨벤션 + 활성 태스크 힌트로 매핑. 애매하면 커밋 메시지를 새 태스크 제목으로. |
| 3 | 브랜치=티켓의 한계(main 직접작업/동시 티켓) | **활성 티켓 명시로 보정.** | `set_active_ticket`이 브랜치 앵커를 오버라이드. 훅/CLI는 "활성 티켓 > 브랜치추론" 순으로 판정. |
| 4 | Obsidian 손편집 반영 안 됨 | **반영 안 해도 됨. 진짜 읽기 전용.** | md는 단방향 export **읽기 미러**. files-first 폴백 폐기(고려 대상에서 제거). 편집은 항상 에이전트/앱 → Postgres. |
| 5 | Codex 훅 부재(Phase 3 래퍼로 미룸) | **Codex 훅 1급으로 승격. 래퍼 불필요.** | 아래 §B. Codex CLI가 동일 훅 표면 네이티브 지원 → 같은 `brain` 스크립트 재사용. |

## B. Codex = 1급 강제 대상 (사실 확인 결과)

**발견:** Codex CLI는 `hooks.json`(또는 config 인라인 `[hooks]`)으로 라이프사이클 훅을 로드하며,
이벤트 표면이 Claude Code와 사실상 1:1이다. → rough-2 §1의 "Phase 1 Claude 전용, Codex는
나중에 래퍼로"를 **뒤집는다.**

### B.1 훅 표면 대응 (엔진 중립)
같은 목적의 훅을 **한 벌의 `brain` 스크립트**로 만들고, Claude/Codex 각각에 **등록만** 다르게 한다.

| 훅 목적 | Claude Code | Codex CLI | 차단/주입 |
|---|---|---|---|
| 부팅 컨텍스트 주입 | `SessionStart` | `SessionStart` | stdout/`additionalContext` 주입 |
| RAG recall 주입 | `UserPromptSubmit` | `UserPromptSubmit` | `additionalContext` 주입(또는 block) |
| 커밋→자동 기록 | `PostToolUse`(Bash `git commit`) | `PostToolUse`(Bash `git commit`) | 실행 후 기록(도구는 이미 실행됨) |
| 미기록 차단(check-sync) | `Stop` (exit 2 + stderr) | `Stop` (구조화 JSON = force-continue) | 턴 종료 차단 |
| 편집 가드(엄격, 선택) | `PreToolUse`(Edit/Write) | `PreToolUse`(apply_patch) | deny |

- **편집 도구 이름 차이:** Claude = `Edit`/`Write`, Codex = `apply_patch`. 커밋 감지는 둘 다
  `PostToolUse` + Bash 커맨드 매칭이라 동일.
- **차단 포맷 차이:** Claude `Stop`은 `exit 2`+stderr로 종료를 막고, Codex `Stop`은
  "force continuation" 구조화 JSON을 낸다. → `brain check-sync`가 **엔진별 출력 포맷**을 냄
  (`brain check-sync --engine claude|codex`, 또는 얇은 어댑터). 판정 로직(편집 vs 기록 정합)은 공유.
- **주입:** `SessionStart`/`UserPromptSubmit`/`PostToolUse`에서 stdout 텍스트가 모델가시 컨텍스트로
  붙음 → recall/부팅 주입이 양 엔진에서 동일하게 동작.

### B.2 운영 주의 (Codex 고유)
- **훅 신뢰(trust):** Codex는 non-managed 커맨드 훅을 **현재 해시로 신뢰 고정**한다. 스크립트가
  바뀌면 재신뢰 필요 → `brain` 훅 스크립트는 **얇은 런처(인자만 다름)**로 고정하고 로직은 `brain`
  바이너리 안에 둬서 재신뢰 빈도를 줄인다.
- **강제 off 가능:** 관리자가 `requirements.toml`의 `hooks` 키로 훅을 끌 수 있음(사내 배포 시 유의).
- 등록 위치: Claude = `.claude/settings(.json)` hooks, Codex = `hooks.json`/config `[hooks]`.
  → 프로젝트 스캐폴드가 **두 파일을 함께** 깔아준다(같은 런처를 가리킴).

출처: OpenAI Codex 공식 문서 — Hooks( https://developers.openai.com/codex/hooks ),
Configuration Reference( https://developers.openai.com/codex/config-reference ).

## C. 앞 문서(rough-2)에 대한 파급 수정

- **§1 결정표 "Codex 1급?" 행 교체:**
  → *"Claude/Codex 모두 동일 훅 표면 보유. 한 벌의 `brain` 스크립트를 양 엔진에 등록만 다르게.
  Codex도 Phase 1 대상. 래퍼는 훅 자체가 없는 엔진(예: 순수 API 루프)에만 폴백."*
- **§5 훅 스케치:** 위 §B.1 표대로 엔진-중립 서술로 일반화. 차단은 엔진별 출력 어댑터로.
- **§8 Strip:** model-routing 거버넌스는 여전히 폐기하되, **엔진 선택(claude|codex)은 유저의 CLI
  선택**으로 남긴다(포인트별 라우팅이 아니라 "지금 어떤 CLI를 켜느냐"). 강제 계층은 엔진 무관.
- **§9 Phase 계획:**
  - **Phase 1** 성공 기준에 *"동일 훅을 Codex에 등록해도 같은 결과(커밋→자동기록, 미기록→차단)"* 추가.
    즉 Claude로 한 사이클 증명 → **같은 스크립트 Codex 등록으로 엔진 동등성까지 Phase 1 범위.**
  - **Phase 3**의 "(선택) Codex 지원 = 래퍼" 항목 **삭제.** 래퍼는 훅 없는 엔진 전용 폴백으로 격하.
- **§10 표:** 위 §A로 대체(5개 전부 resolved).

## D. 확정 후 Phase 1 재정의 (달라진 부분만)

```
Phase 1 — 최소 증명(엔진 동등)
- MCP 서버: ensure_project/create_ticket/add_task/set_task_status/remember/recall
- 훅 2개(엔진-중립 런처): PostToolUse(commit→record) + Stop(check-sync 차단)
- brain CLI: record-commit / check-sync --engine / recall
- 앵커: branch=ticket, 오버라이드 set_active_ticket
- 등록: Claude(.claude) + Codex(hooks.json) 둘 다
- 성공 기준:
    (a) claude에서 브랜치 파고 커밋 → 태스크 자동 기록, 기록 없이는 턴 안 끝남
    (b) codex에서 같은 스크립트로 (a)와 동일하게 동작   ← 엔진 동등성
```

미해결로 남는 것(의도적 이월):
- 한 커밋에 다중 태스크의 **정확한** 자동 분해(당분간 컨벤션+힌트로만).
- 훅 자체가 없는 실행 경로(순수 API/타 에이전트)용 래퍼 — 필요할 때만.

---

**결론:** rough-2의 5개 열린 이슈 확정. 특히 Codex가 네이티브 훅을 갖는 걸 확인해
**강제(enforcement)를 엔진-중립 한 벌로** 설계할 수 있게 됐고, Codex는 래퍼 없이 Phase 1부터
1급이 된다. 나머지 4개는 rough-2 권고안 그대로(감지 보완·1커밋1태스크·활성티켓 보정·읽기전용 export).
