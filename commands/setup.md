---
description: agent-brain 원커맨드 셋업 — python env, DB(docker), 설정 파일, 진단까지
---

agent-brain 플러그인의 셋업/진단을 수행하라. 순서대로:

1. **Python env**: `sh "${CLAUDE_PLUGIN_ROOT}/bin/brain-launcher.sh" provision`
2. **DB 기동**: `docker compose -f "${CLAUDE_PLUGIN_ROOT}/docker-compose.yml" up -d db`
   (docker가 없거나 사용자가 별도 Postgres를 쓰면 건너뛰고 3에서 URL만 맞춘다.
   보드/뷰어까지 원하면 `up -d` 전체. compose 프로젝트명은 `agent-brain`으로
   고정되어 있어 어느 경로에서 올려도 중복 기동되지 않는다.)
3. **설정 파일**: `~/.config/agent-brain/env`가 없으면 생성:
   ```sh
   mkdir -p ~/.config/agent-brain && cat > ~/.config/agent-brain/env <<'EOF'
   DATABASE_URL=postgresql+psycopg://brain:brain@localhost:5432/brain
   BRAIN_EMBEDDINGS=
   EOF
   ```
   포트는 실제 db 퍼블리시 포트(`docker compose ps`)와 반드시 일치시킬 것.
   셸 env가 이미 있으면 그 값이 우선한다(런처가 보존).
4. **스키마**: `"${CLAUDE_PLUGIN_ROOT}/.venv/bin/alembic" -c "${CLAUDE_PLUGIN_ROOT}/alembic.ini" upgrade head`
   (DATABASE_URL을 3의 값으로 export한 채 실행)
5. **중복 제거**: `claude mcp list`에 수동 등록된 `agent-brain`이 있으면
   `claude mcp remove agent-brain`으로 제거하라 — 플러그인이 같은 이름의 MCP
   서버를 번들하므로 수동 등록은 중복이다.
6. **진단(doctor)**: 아래를 모두 확인해 결과를 표로 보고하라:
   - `sh "${CLAUDE_PLUGIN_ROOT}/bin/brain-launcher.sh" mcp` 를 3초 timeout으로
     실행했을 때 즉시 크래시하지 않는가 (DB 접속 오류면 그 에러를 보여줄 것 —
     connect_timeout=5라 5초 내 명시적으로 실패한다)
   - DB에 `nodes` 테이블이 존재하는가
   - 훅이 등록되어 있는가 (`/hooks` 또는 플러그인 hooks.json 존재)
7. 사용자에게 안내: **새 claude 세션부터** 훅/MCP가 적용된다. 사용법은 브랜치
   파고(`git switch -c feature/…`) 커밋하면 끝 — 티켓/태스크가 자동 기록된다.
