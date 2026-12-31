"""Project enrollment and authorization policy.

@spec CTRL-POLICY-001, CTRL-POLICY-002, CTRL-POLICY-003
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

POLICY_PATH = Path("~/.modok/controller/policy.toml").expanduser()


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


@dataclass(frozen=True)
class PolicyConfig:
    projects: dict[str, ProjectPolicy]  # keyed by project_slug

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
            )
            projects[policy.project_slug] = policy

        return cls(projects=projects)

    def project(self, project_slug: str) -> ProjectPolicy | None:
        # @spec CTRL-POLICY-002, CTRL-POLICY-008
        return self.projects.get(project_slug)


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
