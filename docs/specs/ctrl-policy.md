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
- [x] **CTRL-POLICY-002** [U]: A repository not present as a `[[projects]]` entry in the policy config shall have no `ProjectPolicy` returned for it; `PolicyConfig.project(repo)` shall return `None` for an unenrolled repo.
- [x] **CTRL-POLICY-003** [U]: When a `[[projects]]` entry omits `trigger_label`, `allowed_branch`, `cloud_permitted`, or `execution_budget_seconds`, the system shall apply the documented defaults (`"modok:ready"`, `"main"`, `False`, `None` respectively) rather than raising a validation error.

---

## Authorization Predicate

- [x] **CTRL-POLICY-004** [U]: `is_authorized_actor(actor_login, actor_type, policy)` shall return `True` if and only if `actor_type` is `ActorType.HUMAN` and `actor_login` is a member of `policy.approved_operators`.
- [x] **CTRL-POLICY-005** [U]: When `actor_type` is `ActorType.BOT`, `ActorType.APP`, or `ActorType.UNKNOWN`, `is_authorized_actor` shall return `False` even when `actor_login` is present in `policy.approved_operators` by name — actor-type classification is checked unconditionally, before and independent of allowlist membership.
- [x] **CTRL-POLICY-006** [U]: When `actor_login` is not present in `policy.approved_operators`, `is_authorized_actor` shall return `False` even when `actor_type` is `ActorType.HUMAN`.
- [x] **CTRL-POLICY-007** [P]: For any `actor_login` string and any `actor_type` other than `ActorType.HUMAN`, `is_authorized_actor` shall return `False`, independent of the contents of `policy.approved_operators` (property-tested across arbitrary allowlist contents, per `docs/controller-property-register.md` CTRL-PROP-005).
