# Controller: Project Enrollment & Authorization Policy

*Execution Controller plane. See `docs/controller-high-level-design.md`. LLDs for this plane live in the shared `docs/llds/` directory with a `ctrl-` filename prefix, per `CLAUDE.md`'s Navigation table — not a separate directory (the M1 tracking issue, #43, said `docs/controller-llds/` in one place; that was wrong and is corrected by this file's actual location).*

## Context and Design Philosophy

M1.1 from `MODOK-Evolution-Plan.md`. Defines the policy data the Authorization Gate (M1.3) checks against: which repositories are enrolled, what label means "ready," which human operators may authorize work, which branch is allowed, and whether cloud workers are permitted. Labels alone are never authorization — a label is necessary but not sufficient, checked against this policy.

The one load-bearing rule this LLD is responsible for getting right, per `docs/adr/0009-revision-specific-authorization.md` (CTRL-PROP-005): **actor classification happens before allowlist membership is even checked.** A non-human actor (bot, GitHub App, service account) fails unconditionally — being present on `approved_operators` by name is irrelevant if the actor type isn't human. This ordering is the adversarial case the property register names explicitly: "an actor that is the issue's author, is on the allowlist by name, but is typed as a bot/App — must still fail the check."

## Config Shape

TOML, mirroring MODOK's own `~/.modok/config.toml` convention, at `~/.modok/controller/policy.toml`:

```toml
[[projects]]
project_slug = "stagehand"              # MUST match modok's own --project slug --
                                         # this is how a journal entry resolves to a policy
repo = "rocketmark/stagehand"           # GitHub "owner/name", for API calls and admission keys
trigger_label = "modok:ready"          # default if omitted
approved_operators = ["alice", "bob"]   # GitHub logins, human operators only
allowed_branch = "main"                 # default if omitted
cloud_permitted = false                 # default if omitted
execution_budget_seconds = 1800          # optional; None = no explicit cap at this layer
```

Multiple `[[projects]]` entries enroll multiple projects. A `project_slug` not present in this file is not enrolled — no run is ever authorized against it, independent of anything else being true.

**`project_slug` is the lookup key, not `repo` (CTRL-POLICY-008, corrected while building M1.2b).** The event journal (M1.2a) is keyed by `modok events --project <slug>` — the diagnostic plane's own project namespace. The Candidate-Event Consumer (M1.2b) reads a journal entry carrying only `project_slug`, and must resolve a policy from that alone before it can even check the trigger label. The first version of this LLD keyed `PolicyConfig` by `repo`, with no field recording `project_slug` at all — there was no way to go from "a journal entry for project X" to "the policy that governs X." `repo` remains a field on `ProjectPolicy` (GitHub API calls and admission keys both need it), just not the lookup key.

## Module Layout

```
controller/src/modok_controller/
    __init__.py
    policy.py       # ActorType, ProjectPolicy, PolicyConfig, is_authorized_actor()
```

## Core Types and Function

```python
class ActorType(str, Enum):
    HUMAN = "human"
    BOT = "bot"
    APP = "app"
    UNKNOWN = "unknown"   # fail-safe: never treated as HUMAN

@dataclass(frozen=True)
class ProjectPolicy:
    project_slug: str   # primary key -- see note above
    repo: str
    trigger_label: str = "modok:ready"
    approved_operators: frozenset[str] = frozenset()
    allowed_branch: str = "main"
    cloud_permitted: bool = False
    execution_budget_seconds: int | None = None

class PolicyConfig:
    projects: dict[str, ProjectPolicy]  # keyed by project_slug
    def project(self, project_slug: str) -> ProjectPolicy | None: ...

def is_authorized_actor(actor_login: str, actor_type: ActorType, policy: ProjectPolicy) -> bool:
    """CTRL-POLICY-004 / CTRL-PROP-005: actor type is checked first and unconditionally.
    A non-human actor_type never returns True, regardless of approved_operators membership."""
    if actor_type is not ActorType.HUMAN:
        return False
    return actor_login in policy.approved_operators
```

`UNKNOWN` exists because GitHub's actor-type signal (`user.type` in the REST API: `"User"`, `"Bot"`, `"Organization"`) is not always unambiguous for every integration pattern (e.g. a GitHub App acting as itself vs. a Bot account) — when the caller (M1.3) cannot confidently classify an actor as human, it must pass `UNKNOWN`, never guess `HUMAN`. `is_authorized_actor` treats `UNKNOWN` exactly like `BOT`/`APP`: fails. This is the fail-safe-not-fail-open rule `docs/adr/0009-revision-specific-authorization.md` requires generally, applied concretely here.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Actor-type check ordering | Type checked first, allowlist second; short-circuits on non-human | Check allowlist first, then type | The adversarial case this property exists for (a bot account that happens to share a name with an allowlisted human) must fail regardless of lookup order in principle, but checking type first makes the code read as "this predicate is fundamentally about type" rather than "an allowlist check with a type filter bolted on" — matches how CTRL-PROP-005 is phrased. |
| Unknown actor type | Fails the check, same as bot/App | Treat `UNKNOWN` as a third, separately-configurable policy | Rejected — adding a policy knob for "how to treat ambiguous actors" is exactly the kind of unnecessary complexity the M0 review asked to be challenged; fail-safe is simpler and strictly safer. |
| Config format | TOML, own file (`~/.modok/controller/policy.toml`) | Reuse `~/.modok/config.toml`, add a `[[controller_projects]]` table | A separate file keeps the controller's config ownership clean — ADR-0001's "never imports `modok.*` internals" extends naturally to "never shares MODOK's own config file schema, read by MODOK's own `ModokConfig` class." |

## Open Questions & Future Decisions

- Where the controller actually obtains `actor_type` for a given GitHub login at runtime (a REST API call, cached, as part of M1.2b/M1.3) is not decided here — this LLD defines the policy predicate `is_authorized_actor` takes it as an already-classified input.

### Superseded M4G

`policy.toml` gains a `[resource_profiles.<name>]` table and `ProjectPolicy` gains a `resource_profile: str = "engineering"` field — see `docs/llds/ctrl-resource-guard.md`, which is the owning LLD for `ResourceProfile` itself and everything that consumes it. This file's own Decisions table entry ("a separate file keeps the controller's config ownership clean") is exactly why resource profiles live here rather than in MODOK's `~/.modok/config.toml`, per ADR-0016's correction to its own original wording.

## References

- `docs/adr/0009-revision-specific-authorization.md`
- `docs/controller-property-register.md` — CTRL-PROP-005
- `docs/controller-high-level-design.md` § Authorization Gate
