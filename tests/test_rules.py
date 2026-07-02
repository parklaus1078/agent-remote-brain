from brain_core.rules import (
    MAX_RULES_CHARS,
    _merge_rule,
    get_global_rules,
    resolve_rules,
    set_global_rules,
    set_project_rules,
)
from brain_core.store import create_project


def test_seed_coding_rules_loads_shipped_file(session):
    rules = get_global_rules(session)
    assert "General Coding Principles" in rules["coding"]  # docs/braindumps seed
    assert rules["planning"] == ""


def test_set_global_rules_partial_update(session):
    set_global_rules(session, planning="plan carefully")
    rules = get_global_rules(session)
    assert rules["planning"] == "plan carefully"
    assert "General Coding Principles" in rules["coding"]  # untouched axis kept


def test_project_override_appended(session):
    create_project(session, "p", "P")
    set_global_rules(session, coding="global rule")
    set_project_rules(session, "p", coding="project rule")
    merged = resolve_rules(session, "p")["coding"]
    assert merged.startswith("global rule")
    assert "# Project-specific rules" in merged and merged.endswith("project rule")
    assert set_project_rules(session, "nope", coding="x") is None


def test_merge_truncates_global_never_the_override():
    merged = _merge_rule("g" * (MAX_RULES_CHARS * 2), "THE OVERRIDE")
    assert len(merged) <= MAX_RULES_CHARS + 100
    assert merged.endswith("THE OVERRIDE")
    assert "[global rules truncated" in merged


def test_oversized_override_is_itself_guarded():
    merged = _merge_rule("small global", "p" * (MAX_RULES_CHARS * 2))
    assert "[... rules truncated" in merged


def test_resolve_rules_without_project(session):
    assert "General Coding Principles" in resolve_rules(session, None)["coding"]
