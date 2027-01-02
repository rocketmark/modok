"""Project enrollment and authorization policy.

@spec CTRL-POLICY-001, CTRL-POLICY-002, CTRL-POLICY-003

M4G (docs/llds/ctrl-resource-guard.md) adds ResourceProfile and
PolicyConfig.resource_profiles to this same file/loader rather than a
second config file or a second unvalidated loader -- this module already
owns policy.toml, and ADR-0016 specifically flagged "one loader, not two"
as the part of its original config decision that actually mattered.

@spec CTRL-POLICY-009, CTRL-POLICY-010, CTRL-POLICY-011
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

POLICY_PATH = Path("~/.modok/controller/policy.toml").expanduser()


@dataclass(frozen=True)
class ResourceProfile:
    """M4G: a named bundle of configurable resource bounds. Field defaults
    are today's pre-M4G hardcoded constants (controller/src/modok_controller/
    execution.py) -- a project whose policy.toml omits [resource_profiles]
    entirely gets identical behavior to before this milestone."""

    name: str
    max_repair_attempts: int = 2
    max_context_retrievals: int = 3
    max_repeated_identical_retrievals: int = 2
    max_execution_wallclock_seconds: int = 1800
    active_context_token_budget: int = 32_000
    reserved_output_tokens: int = 4_000
    work_packet_max_bytes: int = 2_000_000
    # None means "no assignment-level cap configured" -- resource_guard
    # skips reconciliation/the usage check entirely rather than treating
    # an unconfigured cap as something to enforce against unconfirmed
    # (and here, simply absent) usage data. Every named profile below
    # sets a real value; only execution.DEFAULT_PROFILE (the pre-M4G
    # backward-compatibility fallback for a caller that never resolved a
    # profile at all) leaves both None.
    assignment_token_budget: int | None = 1_000_000
    assignment_cloud_budget_usd: float | None = 0.0


#: Three shipped defaults (M4G) -- not a closed enum. A project's
#: resource_profile names a key into PolicyConfig.resource_profiles,
#: which falls back to this dict for any name not overridden in
#: policy.toml's own [resource_profiles.*] tables (CTRL-POLICY-009/010).
DEFAULT_RESOURCE_PROFILES: dict[str, ResourceProfile] = {
    "routine": ResourceProfile(
        name="routine",
        active_context_token_budget=8_000,
        reserved_output_tokens=2_000,
        assignment_token_budget=200_000,
    ),
    "engineering": ResourceProfile(name="engineering"),
    "research": ResourceProfile(
        name="research",
        max_repair_attempts=4,
        max_context_retrievals=8,
        max_repeated_identical_retrievals=3,
        max_execution_wallclock_seconds=7_200,
        active_context_token_budget=64_000,
        work_packet_max_bytes=4_000_000,
        assignment_token_budget=5_000_000,
        assignment_cloud_budget_usd=5.0,
    ),
}


class ActorType(str, Enum):
    """GitHub actor classification. UNKNOWN is the fail-safe default -- a caller
    that cannot confidently classify an actor as human must pass UNKNOWN, never
    guess HUMAN. See docs/llds/ctrl-policy-config.md."""

    HUMAN = "human"
    BOT = "bot"
    APP = "app"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ProjectPolicy:
    # project_slug is the primary key (CTRL-POLICY-008): it is what connects
    # this policy to the diagnostic plane's event journal, which is keyed by
    # `modok events --project <slug>`, not by repo. repo ("owner/name") is a
    # separate field, needed for GitHub API calls and admission keys, but is
    # not how policy is looked up -- found as a real gap while building
    # M1.2b, which needs to resolve a journal entry's project_slug to a
    # policy before it can even ask "is the trigger label present."
    project_slug: str
    repo: str
    trigger_label: str = "modok:ready"
    approved_operators: frozenset[str] = field(default_factory=frozenset)
    allowed_branch: str = "main"
    cloud_permitted: bool = False
    execution_budget_seconds: int | None = None
    # M4.4: the local filesystem checkout execute/verify runs against.
    # Optional and None by default -- a project with no local_repo_path
    # configured cannot reach EXECUTING's real work at all, which is a
    # deliberate extra safety rail on top of "production execution stays
    # disabled pending #45," not a gap to be filled in eagerly.
    local_repo_path: Path | None = None
    # M4G: names a key into PolicyConfig.resource_profiles (falling back to
    # DEFAULT_RESOURCE_PROFILES). "engineering" -- today's exact hardcoded
    # values -- is the default for a project that doesn't name one.
    resource_profile: str = "engineering"


@dataclass(frozen=True)
class PolicyConfig:
    projects: dict[str, ProjectPolicy]  # keyed by project_slug
    # M4G: keyed by profile name; only names actually present in
    # policy.toml's own [resource_profiles.*] tables -- resolve_profile
    # falls back to DEFAULT_RESOURCE_PROFILES for everything else.
    resource_profiles: dict[str, ResourceProfile] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> PolicyConfig:
        # @spec CTRL-POLICY-001
        policy_path = path if path is not None else POLICY_PATH
        with open(policy_path, "rb") as f:
            raw = tomllib.load(f)

        projects: dict[str, ProjectPolicy] = {}
        for entry in raw.get("projects", []):
            # @spec CTRL-POLICY-003 -- defaults applied via ProjectPolicy's own
            # field defaults; only keys present in the TOML entry are passed.
            policy = ProjectPolicy(
                project_slug=entry["project_slug"],
                repo=entry["repo"],
                trigger_label=entry.get("trigger_label", "modok:ready"),
                approved_operators=frozenset(entry.get("approved_operators", [])),
                allowed_branch=entry.get("allowed_branch", "main"),
                cloud_permitted=entry.get("cloud_permitted", False),
                execution_budget_seconds=entry.get("execution_budget_seconds"),
                local_repo_path=(
                    Path(entry["local_repo_path"]).expanduser()
                    if entry.get("local_repo_path")
                    else None
                ),
                resource_profile=entry.get("resource_profile", "engineering"),
            )
            projects[policy.project_slug] = policy

        # @spec CTRL-POLICY-009
        resource_profiles: dict[str, ResourceProfile] = {}
        for profile_name, fields in raw.get("resource_profiles", {}).items():
            defaults = DEFAULT_RESOURCE_PROFILES.get(profile_name, ResourceProfile(name=profile_name))
            resource_profiles[profile_name] = ResourceProfile(
                name=profile_name,
                max_repair_attempts=fields.get("max_repair_attempts", defaults.max_repair_attempts),
                max_context_retrievals=fields.get(
                    "max_context_retrievals", defaults.max_context_retrievals
                ),
                max_repeated_identical_retrievals=fields.get(
                    "max_repeated_identical_retrievals", defaults.max_repeated_identical_retrievals
                ),
                max_execution_wallclock_seconds=fields.get(
                    "max_execution_wallclock_seconds", defaults.max_execution_wallclock_seconds
                ),
                active_context_token_budget=fields.get(
                    "active_context_token_budget", defaults.active_context_token_budget
                ),
                reserved_output_tokens=fields.get(
                    "reserved_output_tokens", defaults.reserved_output_tokens
                ),
                work_packet_max_bytes=fields.get(
                    "work_packet_max_bytes", defaults.work_packet_max_bytes
                ),
                assignment_token_budget=fields.get(
                    "assignment_token_budget", defaults.assignment_token_budget
                ),
                assignment_cloud_budget_usd=fields.get(
                    "assignment_cloud_budget_usd", defaults.assignment_cloud_budget_usd
                ),
            )

        return cls(projects=projects, resource_profiles=resource_profiles)

    def project(self, project_slug: str) -> ProjectPolicy | None:
        # @spec CTRL-POLICY-002, CTRL-POLICY-008
        return self.projects.get(project_slug)

    def resolve_profile(self, project_slug: str) -> ResourceProfile:
        """@spec CTRL-POLICY-010, CTRL-POLICY-011 -- raises for an
        unenrolled project (fail-closed, matching project()'s existing
        None-for-unenrolled discipline rather than authorizing governance
        for a project with no policy at all); falls back to
        DEFAULT_RESOURCE_PROFILES for an enrolled project naming a profile
        not present in this file's own [resource_profiles.*] tables."""
        policy = self.project(project_slug)
        if policy is None:
            raise KeyError(f"project {project_slug!r} is not enrolled; cannot resolve a resource profile")
        return self.resource_profiles.get(
            policy.resource_profile,
            DEFAULT_RESOURCE_PROFILES.get(
                policy.resource_profile, ResourceProfile(name=policy.resource_profile)
            ),
        )


def is_authorized_actor(actor_login: str, actor_type: ActorType, policy: ProjectPolicy) -> bool:
    """CTRL-POLICY-004, CTRL-POLICY-005, CTRL-POLICY-006, CTRL-POLICY-007.

    Actor type is checked first and unconditionally -- a non-human actor_type
    never returns True, regardless of approved_operators membership. This
    implements CTRL-PROP-005 (docs/controller-property-register.md): no agent
    or service identity may ever authorize its own execution, even if it
    happens to share a name with an allowlisted human operator.
    """
    if actor_type is not ActorType.HUMAN:
        return False
    return actor_login in policy.approved_operators
