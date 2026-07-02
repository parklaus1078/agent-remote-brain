"""brain_cli — the deterministic commands the lifecycle hooks call.

Enforcement-as-code: recording is a side effect of actions the agent takes
anyway (git commit, turn end), never a model choice. Thin launchers in
.brain/hooks/*.sh call these; the logic lives here so the launcher scripts
stay byte-stable (Codex pins hook trust to the script hash).
"""
