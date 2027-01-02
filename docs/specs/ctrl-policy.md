# Controller: Policy Specs

Specs for `modok_controller.policy` — project enrollment and authorization policy.

LLD: `docs/llds/ctrl-policy-config.md`

---

## Test Level Convention

See `docs/testing-standard.md` for full definitions.

- **[U]** — Unit test with mocked dependencies.
- **[P]** — Property test (`hypothesis`). Implies [U].

---

## Project Enrollment

- [x] **CTRL-POLICY-001** [U]: The system shall load project enrollment from `~/.modok/controller/policy.toml`, expanding `~` via `Path.expanduser()`.
- [x] **CTRL-POLICY-002** [U]: A `project_slug` not present as a `[[projects]]` entry in the policy config shall have no `ProjectPolicy` returned for it; `PolicyConfig.project(project_slug)` shall return `None` for an unenrolled project.
- [x] **CTRL-POLICY-003** [U]: When a `[[projects]]` entry omits `trigger_label`, `allowed_branch`, `cloud_permitted`, or `execution_budget_seconds`, the system shall apply the documented defaults (`"modok:ready"`, `"main"`, `False`, `None` respectively) rather than raising a validation error.
- [x] **CTRL-POLICY-008** [U]: `PolicyConfig` shall be keyed and looked up by `project_slug` (matching the diagnostic plane's `modok events --project <slug>` identifier), not by `repo` — a `[[projects]]` entry's `repo` field is carried on `ProjectPolicy` for GitHub API/admission-key purposes but is never the lookup key. **Correction, found while building M1.2b**: the first version of this spec (and `ProjectPolicy`) keyed and looked up by `repo`, with no way to resolve a journal entry's `project_slug` to a policy at all — corrected here rather than carried forward as a latent gap.

---

## Authorization Predicate

- [x] **CTRL-POLICY-004** [U]: `is_authorized_actor(actor_login, actor_type, policy)` shall return `True` if and only if `actor_type` is `ActorType.HUMAN` and `actor_login` is a member of `policy.approved_operators`.
- [x] **CTRL-POLICY-005** [U]: When `actor_type` is `ActorType.BOT`, `ActorType.APP`, or `ActorType.UNKNOWN`, `is_authorized_actor` shall return `False` even when `actor_login` is present in `policy.approved_operators` by name — actor-type classification is checked unconditionally, before and independent of allowlist membership.
- [x] **CTRL-POLICY-006** [U]: When `actor_login` is not present in `policy.approved_operators`, `is_authorized_actor` shall return `False` even when `actor_type` is `ActorType.HUMAN`.
- [x] **CTRL-POLICY-007** [P]: For any `actor_login` string and any `actor_type` other than `ActorType.HUMAN`, `is_authorized_actor` shall return `False`, independent of the contents of `policy.approved_operators` (property-tested across arbitrary allowlist contents, per `docs/controller-property-register.md` CTRL-PROP-005).

---

## Resource profiles (M4G)

LLD: `docs/llds/ctrl-resource-guard.md`. See that file's Config Shape for the `[resource_profiles.<name>]` table.

- [x] **CTRL-POLICY-009** [U]: `PolicyConfig.load` shall parse every `[resource_profiles.<name>]` table into a `ResourceProfile` keyed by `<name>`, applying `ResourceProfile`'s documented field defaults for any field omitted from a given table.
- [x] **CTRL-POLICY-010** [U]: A `[[projects]]` entry omitting `resource_profile` shall default to `"engineering"`; `PolicyConfig.resolve_profile(project_slug)` shall return that project's named profile, falling back to `DEFAULT_RESOURCE_PROFILES[name]` when `name` is not present among the parsed `[resource_profiles.*]` tables.
- [x] **CTRL-POLICY-011** [U]: `PolicyConfig.resolve_profile` shall raise (never return a default-constructed `ResourceProfile` or `None`) when `project_slug` is not enrolled at all — resolving a profile for an unenrolled project fails closed, consistent with `project()`'s existing `None`-for-unenrolled behavior (CTRL-POLICY-002) rather than silently authorizing governance for a project with no policy.
