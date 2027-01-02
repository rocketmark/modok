"""Tests for modok_controller.policy -- project enrollment and authorization policy.
Written before implementation (Phase 5). Each test cites its EARS spec via @spec.
"""

from __future__ import annotations

from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from modok_controller.policy import ActorType, PolicyConfig, ResourceProfile, is_authorized_actor

MINIMAL_POLICY = """\
[[projects]]
project_slug = "stagehand"
repo = "rocketmark/stagehand"
trigger_label = "modok:ready"
approved_operators = ["alice", "bob"]
allowed_branch = "main"
cloud_permitted = false
execution_budget_seconds = 1800
"""

DEFAULTS_POLICY = """\
[[projects]]
project_slug = "stagehand"
repo = "rocketmark/stagehand"
approved_operators = ["alice"]
"""


def write_policy(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


# ---------------------------------------------------------------------------
# Project enrollment
# ---------------------------------------------------------------------------


# @spec CTRL-POLICY-001
def test_policy_loads_from_expanded_path(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", MINIMAL_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()

    policy = config.project("stagehand")
    assert policy is not None
    assert policy.repo == "rocketmark/stagehand"


# @spec CTRL-POLICY-002, CTRL-POLICY-008
def test_policy_lookup_is_by_project_slug_not_repo(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", MINIMAL_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()

    assert config.project("rocketmark/stagehand") is None  # repo is not the lookup key
    assert config.project("stagehand") is not None


# @spec CTRL-POLICY-002
def test_unenrolled_repo_returns_none(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", MINIMAL_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()

    assert config.project("someone-else-unrelated-project") is None


# @spec CTRL-POLICY-003
def test_omitted_fields_apply_documented_defaults(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", DEFAULTS_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()
    policy = config.project("stagehand")

    assert policy is not None
    assert policy.trigger_label == "modok:ready"
    assert policy.allowed_branch == "main"
    assert policy.cloud_permitted is False
    assert policy.execution_budget_seconds is None


# ---------------------------------------------------------------------------
# Authorization predicate
# ---------------------------------------------------------------------------


def _policy(approved=("alice", "bob")):
    from modok_controller.policy import ProjectPolicy

    return ProjectPolicy(project_slug="stagehand", repo="rocketmark/stagehand", approved_operators=frozenset(approved))


# @spec CTRL-POLICY-004
def test_human_on_allowlist_is_authorized():
    assert is_authorized_actor("alice", ActorType.HUMAN, _policy()) is True


# @spec CTRL-POLICY-005
def test_bot_on_allowlist_by_name_is_not_authorized():
    """The adversarial case CTRL-PROP-005 names explicitly: an actor typed as a
    bot/App that happens to be on the allowlist by name must still fail."""
    assert is_authorized_actor("alice", ActorType.BOT, _policy(approved=("alice",))) is False


# @spec CTRL-POLICY-005
def test_app_on_allowlist_by_name_is_not_authorized():
    assert is_authorized_actor("alice", ActorType.APP, _policy(approved=("alice",))) is False


# @spec CTRL-POLICY-005
def test_unknown_actor_type_is_never_authorized():
    assert is_authorized_actor("alice", ActorType.UNKNOWN, _policy(approved=("alice",))) is False


# @spec CTRL-POLICY-006
def test_human_not_on_allowlist_is_not_authorized():
    assert is_authorized_actor("eve", ActorType.HUMAN, _policy()) is False


# @spec CTRL-POLICY-007
@given(
    actor_login=st.text(min_size=1, max_size=40),
    actor_type=st.sampled_from([ActorType.BOT, ActorType.APP, ActorType.UNKNOWN]),
    allowlist=st.sets(st.text(min_size=1, max_size=40), max_size=10),
)
def test_non_human_never_authorized_regardless_of_allowlist_contents(
    actor_login, actor_type, allowlist
):
    from modok_controller.policy import ProjectPolicy

    policy = ProjectPolicy(project_slug="x", repo="x/y", approved_operators=frozenset(allowlist))
    assert is_authorized_actor(actor_login, actor_type, policy) is False


# ---------------------------------------------------------------------------
# Resource profiles (M4G)
# ---------------------------------------------------------------------------

RESOURCE_PROFILES_POLICY = """\
[resource_profiles.research]
max_repair_attempts = 9
active_context_token_budget = 99000

[[projects]]
project_slug = "stagehand"
repo = "rocketmark/stagehand"
approved_operators = ["alice"]
resource_profile = "research"

[[projects]]
project_slug = "other"
repo = "rocketmark/other"
approved_operators = ["alice"]
"""


# @spec CTRL-POLICY-009
def test_resource_profiles_parsed_with_field_defaults_for_omitted_keys(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", RESOURCE_PROFILES_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()

    research = config.resource_profiles["research"]
    assert research.max_repair_attempts == 9  # overridden
    assert research.active_context_token_budget == 99000  # overridden
    assert research.max_context_retrievals == 8  # DEFAULT_RESOURCE_PROFILES["research"]'s own default, not overridden


# @spec CTRL-POLICY-010
def test_project_omitting_resource_profile_defaults_to_engineering(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", RESOURCE_PROFILES_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()

    assert config.project("other").resource_profile == "engineering"
    resolved = config.resolve_profile("other")
    assert resolved.name == "engineering"
    assert resolved.max_repair_attempts == 2  # DEFAULT_RESOURCE_PROFILES["engineering"]


# @spec CTRL-POLICY-010
def test_resolve_profile_falls_back_to_default_for_unconfigured_profile_name(tmp_path, monkeypatch):
    """stagehand names "research", which IS configured above -- this test
    names a profile that exists on the project but was never given its own
    [resource_profiles.*] table at all."""
    policy_path = write_policy(
        tmp_path / "policy.toml",
        """\
[[projects]]
project_slug = "stagehand"
repo = "rocketmark/stagehand"
approved_operators = ["alice"]
resource_profile = "routine"
""",
    )
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()
    resolved = config.resolve_profile("stagehand")

    assert resolved.name == "routine"
    assert resolved.active_context_token_budget == 8_000  # DEFAULT_RESOURCE_PROFILES["routine"]


# @spec CTRL-POLICY-010
def test_resolve_profile_uses_overridden_values_when_configured(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", RESOURCE_PROFILES_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()
    resolved = config.resolve_profile("stagehand")

    assert resolved.max_repair_attempts == 9
    assert resolved.active_context_token_budget == 99000


# @spec CTRL-POLICY-011
def test_resolve_profile_raises_for_unenrolled_project(tmp_path, monkeypatch):
    policy_path = write_policy(tmp_path / "policy.toml", RESOURCE_PROFILES_POLICY)
    monkeypatch.setattr("modok_controller.policy.POLICY_PATH", policy_path)

    config = PolicyConfig.load()

    try:
        config.resolve_profile("never-enrolled")
        assert False, "expected KeyError for an unenrolled project"
    except KeyError:
        pass


def test_default_resource_profile_is_a_resource_profile_instance():
    # Sanity check on the type itself, independent of any TOML parsing.
    profile = ResourceProfile(name="custom", max_repair_attempts=7)
    assert profile.max_repair_attempts == 7
    assert profile.max_context_retrievals == 3  # dataclass field default
