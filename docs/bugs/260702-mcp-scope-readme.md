# README의 MCP 등록 명령이 프로젝트-한정 스코프로 등록됨

## 증상 (결과)
사용자가 README §4대로 설정 후 `~/projects/SQewL`에서 claude를 열었으나
agent-brain MCP가 인식되지 않음. `~/.claude.json` 조사 결과 agent-brain이
전역(user) `mcpServers`가 아니라 `projects["/home/kay/agent-remote-brain"]`
아래에만 등록되어 있었음 — 등록을 실행한 디렉토리에서만 보이는 상태.

## 원인
`claude mcp add`의 **기본 스코프는 local(현재 프로젝트 한정)**인데, README가
"(전역 1회면 충분)"이라고 안내하면서 명령에는 `--scope user`를 누락했다.
README를 그대로 따르면 등록을 실행한 디렉토리 밖에서는 서버가 안 보이는 것이
정확히 문서가 만든 증상. 문서 버그.

## 선택한 솔루션
기존 local 등록 제거 후 `claude mcp add --scope user agent-brain -- …`로
재등록. README §4의 명령을 `--scope user` 포함으로 수정.

## 그 솔루션을 택한 이유
- 대안 1: 대상 레포마다 local 등록 → 레포마다 반복 작업 + "전역 1회" 설계
  의도(어느 체크아웃에서든 같은 브레인)와 불일치.
- 대안 2: `.mcp.json`(project 스코프, 커밋 공유) → 이 서버는 머신-로컬
  경로(pyenv venv)를 가리켜 레포에 커밋하면 다른 머신에서 깨짐.
- user 스코프가 "한 머신의 모든 프로젝트에서 하나의 브레인" 모델과 정확히 일치.

## 검증
`~/projects/SQewL`에서 `claude mcp list` → `agent-brain … ✔ Connected`.
