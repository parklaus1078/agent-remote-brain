# 플러그인 캐시 provision이 repo venv의 import 포인터를 오염

## 증상 (결과)
`src/brain_cli/main.py`를 수정했는데 repo `.venv`로 돌린 테스트가 **구 코드**로
동작(신규 auto-ticket 테스트 실패, 구 메시지 출력). 확인 결과
`.venv/bin/python`의 `brain_cli` 로드 경로가 리포가 아니라
`~/.claude/plugins/cache/agent-brain/agent-brain/0.1.0/src/…`(설치 시점
스냅샷)를 가리키고 있었음.

## 원인
플러그인 캐시 복사본에 대해 `brain-launcher.sh provision`을 테스트로 실행했을 때,
provision의 `pip install -e "$ROOT[…]"`(editable)가 개입된 경로에서 repo
`.venv`의 editable 포인터가 캐시 경로로 재작성됨. editable 설치는 "코드 위치를
가리키는 포인터"라, 다른 체크아웃을 대상으로 실행되면 기존 환경의 포인터를
하이재킹할 수 있다. (정확한 오염 시퀀스는 완전히 재구성하지 못함 — pip의
sys.executable 로그와 캐시/repo 양쪽 venv 상태가 혼재. 아래 해법은 경로가
무엇이었든 해당 **계급 전체를 제거**한다.)

## 선택한 솔루션
1. repo `.venv`를 리포 대상으로 재-editable 설치해 포인터 원복 (즉효).
2. **launcher의 provision을 비-editable(`pip install "$ROOT[…]"`)로 변경** —
   플러그인 캐시는 불변 스냅샷이라 editable의 유일한 효용(라이브 편집)이
   없고, 포인터 하이재킹 계급만 남기 때문. 오염됐던 캐시 `.venv`는 삭제.

## 그 솔루션을 택한 이유
- 대안 1: 오염 시퀀스 완전 규명 후 조건부 방어 → 규명 비용이 크고, editable을
  캐시에 쓸 이유 자체가 없으므로 제거가 더 단순·완전(KISS).
- 비-editable의 트레이드오프를 확인함: site-packages 설치에서는 rules 시드
  (`docs/braindumps/…`)를 못 찾지만 `_seed_coding_rules`가 우아하게 빈값
  폴백하고, `.env` 상향 탐색도 안 되지만 플러그인 경로는 애초에
  `~/.config/agent-brain/env`가 정본이라 설계와 정합.
- 이 머신처럼 CLAUDE_PLUGIN_ROOT가 **원본 리포**로 해석되는 경우(로컬
  마켓플레이스)는 기존 editable repo `.venv`를 그대로 써 라이브 반영이 유지된다.

## 검증
재설치 후 로드 경로 = `/home/kay/agent-remote-brain/src/…` 확인, 전체 스위트
**104 passed** (auto-ticket 신규 테스트 포함), SQewL에서 플러그인 MCP
`✔ Connected` 유지.
