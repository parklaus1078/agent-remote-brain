---
description: braindump → 결정 루프 → 아키텍처/이점 → 상세 기획 → 티켓 자동 분해 (기획 파이프라인)
argument-hint: "<rough braindump 또는 braindump 파일 경로>"
---

사용자의 기획 파이프라인을 끝까지 드라이브하라. 입력: $ARGUMENTS (rough braindump).
시작 전에 `ensure_project`로 현재 레포의 프로젝트를 확정하고, `recall`로 이
주제의 과거 결정을 먼저 확인하라.

## 단계 1 — 결정 루프 (미해결 이슈가 0이 될 때까지 반복)

superpowers의 brainstorming 스킬을 사용해서:
1. braindump에서 **결정이 필요한 빈 부분**들을 찾아 질문으로 만든다
   (AskUserQuestion — 라운드당 2~4개, 각 질문에 선택지+추천 포함).
2. 답을 받으면 라운드마다 정리한다:
   - **해결된 고민**: 어떤 선택지 중 무엇을 골랐고 **왜** (사용자가 말한 이유
     그대로 — 미화 금지)
   - **미해결 이슈**: 아직 열린 것들
3. 해결된 결정은 즉시 `remember(project, "<결정+이유>", kind='decision')`으로
   기록하고, 라운드 결과를 `docs/braindumps/{YYMMDD}-{주제}-rough-{n}.md`로
   저장한다 (rough-1, rough-2, … 사용자의 기존 컨벤션).
4. 미해결 이슈가 남아 있으면 다음 라운드로. **0이 되면 단계 2로.**

## 단계 2 — 아키텍처 + 사용자 이점

`docs/plans/{YYMMDD}-{주제}-plan.md` 작성:
- 시스템 아키텍처 (컴포넌트/데이터 흐름/스택)
- **이 프로덕트가 사용자에게 주는 이점 — 합리화 금지**: 기존 대안이 이미 잘하는
  것을 먼저 인정하고, 그 대안이 구조적으로 못 주는 것만 이점으로 적는다.
  각 이점에 정직한 한계/비용을 병기한다.
- 핵심 결정들은 `remember`로 기록. 사용자 검수를 받고 승인 후 단계 3으로.

## 단계 3 — 상세 기획 → 티켓 분해

1. `docs/plans/{YYMMDD}-{주제}-impl-plan.md` 작성: 기능별 상세 구현 계획
   (스키마/시그니처/검증 가능한 성공 기준/테스트 전략).
2. 사용자 승인 후 **기능 단위 = 티켓**으로 자동 분해:
   - 기능마다 `create_ticket(project, title, intent=<기획서 해당 섹션 요지>,
     branch="feature/<슬러그>")`
   - 티켓마다 구현 스텝을 `add_task(ticket, title, intent, acceptance=[검증
     가능한 기준])`로 분해 (1 태스크 = 1 커밋 크기로)
   - 의존 관계는 `block_task(후행, reason, blocked_by=선행)`, 순서는
     `reprioritize`
3. 보드(web 뷰어)에서 확인 가능함을 안내하고, `/agent-brain:drive`로 자율
   실행을 시작할 수 있음을 알려라. 여기서 멈추고 사용자 선택을 기다린다.

규칙: 각 단계의 산출물 문서는 저장 전에 사용자에게 요지를 보고한다. 문서 저장은
훅이 기록을 강제하지 못하는 영역이므로(코드 아님) remember를 빼먹지 말 것.
