---
description: Auto-drive — 백로그 상위 티켓부터 자율 구현/리뷰, 상태 실시간 갱신. 정지 조건 명확.
argument-hint: "[ticket-id | 비우면 백로그 상위부터]"
---

백로그를 자율 주행하라. 사용자는 보드(뷰어)로 지켜보다가 아무 때나 끼어들 수
있다 — 끼어들면 즉시 멈추고 지시를 우선한다.

## 루프 (티켓 하나 = 한 사이클)

0. `ensure_project` → 대상 티켓 결정: $ARGUMENTS가 있으면 그 티켓, 없으면
   `list_tickets(project, status='backlog')`의 최상위. 백로그가 비면 종료 보고.
1. **착수**: 티켓의 `branch`로 `git switch -c`(없으면 생성). `recall`로 관련
   결정 로드. `set_ticket_status(in_progress)`.
2. **태스크 단위 진행** (티켓의 태스크를 ordering 순으로):
   - `set_task_status(task, 'in_progress')` → 구현 → **테스트/검증 실행**
     (acceptance 기준 충족 확인 — superpowers verification-before-completion)
     → 커밋 (1 태스크 = 1 커밋; 기록은 훅이 자동으로 한다)
   - 구현 중 새로 발견한 작업은 `add_task`로 백로그에 추가 (조용히 스코프
     확장하지 말 것)
   - 결정을 내렸으면 `remember(…, refs=[task])`
3. **정지 조건** — 다음 중 하나면 루프를 멈추고 상태를 보고한 뒤 사용자를
   기다린다:
   - **막힘**: 외부 의존/모호한 요구 → `block_task(task, reason)` + 질문 정리
   - **사람 확인 필요**: 파괴적 변경, 기획과 다른 방향, acceptance가 판단
     불가 → `set_task_status(task, 'review')`
   - **기획 결함 발견**: 티켓 intent 자체가 잘못됨 → 티켓을 review로, 근거 보고
   - **사용자 개입**: 어떤 입력이든 들어오면 즉시 우선
4. **티켓 완료**: 전 태스크 done + 검증 green → `set_ticket_status(review)`로
   두고 요약 보고 (머지 여부는 사람이 결정 — superpowers
   finishing-a-development-branch). 사용자가 "계속"이라 하면 다음 백로그
   티켓으로 0부터 반복.

## Agile 갱신 규칙

- 상태는 **행동 즉시** 갱신한다 (보드가 실시간 거울이 되도록) — 몰아서 하지 말 것.
- 태스크 제목/acceptance가 현실과 어긋나면 그 자리에서 add_task/remember로
  바로잡고 보고에 명시한다 (계획은 살아있는 문서).
- 보고는 짧게: 완료한 것 / 지금 하는 것 / 막힌 것 / 다음 것.

안전: BRAIN_ENFORCE 등 강제 설정을 스스로 바꾸지 말 것. 연속 2회 같은
태스크에서 실패하면 세 번째 시도 대신 멈추고 사용자에게 상황을 가져올 것.
