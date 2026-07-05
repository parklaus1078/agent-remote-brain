# agent-brain 워크플로우 (Codex용 — AGENTS.md에 붙여넣기)

> Codex에는 플러그인/슬래시 커맨드가 없으므로, 이 내용을 대상 레포의
> `AGENTS.md`(또는 `~/.codex/AGENTS.md` 전역)에 추가한다. MCP 도구는
> `~/.codex/config.toml`의 `[mcp_servers.agent-brain]` 등록으로 동일하게 쓴다.

## 상시 규칙 (project-tracker)

- 새 작업 대화 시작 시 `recall(주제)`로 과거 결정을 먼저 확인한다.
- 방향이 정해지면 `remember(project, text, refs=[…])`로 결정을 기록한다.
- 외부 참조자료(공식 문서 export/PDF)는 `ingest_document(path)` — 디렉토리
  통째 가능, 공용 `library`로 들어가 모든 프로젝트 recall에 뜬다.
- 코드 작업은 브랜치=티켓이며 **git 분기는 에이전트가 직접 한다**(사용자에게
  요구 금지): `create_ticket(project, title, intent, branch="feature/<슬러그>")`
  → `git switch -c feature/<슬러그>`. 티켓 없이 feature 브랜치에서 커밋하면
  훅이 브랜치명으로 티켓을 자동 생성한다(intent가 비므로 선-생성 권장).
  main에서 계속 갈 땐 `set_active_ticket`(브랜치 무관 최우선 앵커). 작업은
  `add_task`로 쪼개고 착수 시 `set_task_status(in_progress)`. **커밋 기록·코드
  링크는 훅이 자동** — 중복 호출 금지. 1 태스크 = 1 커밋.

## "pipeline" 요청 시 (기획 파이프라인)

1. **결정 루프**: braindump에서 결정이 필요한 빈 곳을 질문(선택지+추천)으로
   만들어 라운드당 2~4개씩 묻고, 라운드마다 "해결된 고민(무엇을/왜 —
   사용자가 말한 이유 그대로)"과 "미해결 이슈"를 정리해
   `docs/braindumps/{YYMMDD}-{주제}-rough-{n}.md`로 저장, 결정은 `remember`.
   미해결 0이 될 때까지 반복.
2. **아키텍처+이점**: `docs/plans/…-plan.md` — 이점은 합리화 금지(기존 대안이
   잘하는 것 먼저 인정, 구조적으로 못 주는 것만 이점으로, 한계 병기). 검수 대기.
3. **상세 기획→티켓**: `…-impl-plan.md` 승인 후 기능=티켓으로 분해:
   `create_ticket(…, branch="feature/<슬러그>")` + 태스크별
   `add_task(…, acceptance=[검증 가능 기준])` + 의존은 `block_task(blocked_by=…)`.

## "drive" / "auto-drive" 요청 시 (자율 주행)

백로그 상위(`list_tickets(status='backlog')`)부터: 브랜치 생성 →
`set_ticket_status(in_progress)` → 태스크 ordering 순으로 [in_progress → 구현 →
검증(acceptance) → 커밋(훅이 기록)] 반복. 상태는 행동 즉시 갱신.
**정지 조건**(멈추고 보고): 막힘=`block_task(reason)` / 사람 판단
필요·파괴적 변경=`review` / 같은 태스크 2회 실패 / 사용자 개입.
티켓 완료 시 `set_ticket_status(review)` 후 요약 보고 — 머지는 사람이 결정.
