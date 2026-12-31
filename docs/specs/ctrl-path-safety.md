# Controller: Path Containment Specs

Specs for `modok_controller.path_safety`.

LLD: `docs/llds/ctrl-path-safety.md`

---

## Test Level Convention

- **[U]** — Unit test.

---

- [x] **CTRL-PATH-001** [U]: `resolve_within(base, candidate)` shall return the resolved path when `candidate` is `base` itself or a path genuinely nested under it.
- [x] **CTRL-PATH-002** [U]: `resolve_within(base, candidate)` shall raise `PathEscapeError` when `candidate` resolves outside `base` via a `..` segment.
- [x] **CTRL-PATH-003** [U]: `resolve_within(base, candidate)` shall raise `PathEscapeError` when `candidate` is a symlink, located inside `base`, that resolves to a target outside `base`.
- [x] **CTRL-PATH-004** [U]: `resolve_within` shall not require `candidate` to already exist on disk (a path about to be written is a valid input).
