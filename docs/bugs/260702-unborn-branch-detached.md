# unborn 브랜치를 detached HEAD로 오분류 (Phase 2)

## 증상 (결과)
`tests/test_cli_context.py::test_session_context_injects_ticket_tasks_decisions` 실패 —
방금 `git switch -c feature/x`로 만든 브랜치(커밋 0개)에서 `session-context`가
"no active ticket (main/detached)"를 출력. 브랜치=티켓 앵커가 유효한 브랜치를 못 봄.
같은 오분류가 record-commit/check-sync의 티켓 판정에도 잠재해 있었음(기존 테스트는
전부 "커밋 후" 시나리오라 통과해서 드러나지 않았음).

## 원인
`brain_core/git.py::current_branch`가 `git rev-parse --abbrev-ref HEAD`를 사용.
이 명령은 **unborn 브랜치(아직 커밋이 없는 새 브랜치)에서 unknown revision 에러**를
내고, 코드는 그 에러를 detached HEAD와 동일하게 처리해 None을 반환했다.
impl plan §6 P1-5는 판정 기준으로 `git symbolic-ref -q HEAD`를 명시했는데,
구현이 rev-parse로 벗어난 것이 근본 원인(기획 이탈).

## 선택한 솔루션
`git symbolic-ref --short -q HEAD`로 교체. unborn 브랜치에서도 브랜치명을 반환하고,
진짜 detached에서만 비-zero 종료(→ None)한다.

## 그 솔루션을 택한 이유
- 대안 1: rev-parse 실패 시 `git branch --show-current` 재시도 → 명령 2회 + 동일
  정보를 두 경로로 얻는 중복. symbolic-ref 하나가 두 경우를 정확히 구분한다.
- 대안 2: "커밋 없는 브랜치는 어차피 곧 커밋된다"며 방치 → 세션 부팅 주입(FR7)이
  새 브랜치 직후(= 티켓 파고 작업 시작하는 가장 흔한 순간)에 틀린 안내를 하게 됨.
- symbolic-ref는 impl plan이 애초 지정한 방식이라 기획-구현 정합도 회복된다.

## 검증
수정 후 전체 스위트 green — 단위 86 passed, Postgres 포함 91 passed
(detached 케이스 회귀 테스트 `test_current_branch_and_detached` 포함).
