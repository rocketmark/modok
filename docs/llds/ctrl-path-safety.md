# Controller: Path Containment (shared by M2.2 and M2.3)

*Execution Controller plane. The one check that makes "no access to shared checkout" (M2.3) and "bounded" file/text operations (M2.2) actually enforceable, not just intended.*

## Context

Both the read-only file-lookup capability (M2.2) and the worktree manager (M2.3) need the identical guarantee: an operation given a path must never read or write outside a declared base directory, even via `..` segments or a symlink pointing outside. Written once here rather than reimplemented slightly differently in two places.

## Module Layout

```
controller/src/modok_controller/path_safety.py
    PathEscapeError(Exception)
    resolve_within(base: Path, candidate: Path | str) -> Path
```

`resolve_within` resolves both `base` and `base / candidate` to their real, symlink-free paths (`Path.resolve(strict=False)` — `strict=False` because the target may not exist yet, e.g. a file about to be written) and raises `PathEscapeError` unless the resolved candidate is `base` itself or genuinely nested under it (`Path.is_relative_to`, checked against the *resolved* paths so a symlink inside `base` pointing outside it is still caught).

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Check against resolved paths | `Path.resolve()` both sides before comparing | String-prefix comparison on the unresolved path | A string-prefix check (`str(candidate).startswith(str(base))`) is defeated trivially by a symlink inside `base` pointing elsewhere, or by a base/candidate pair like `/repo` vs `/repo-other` sharing a textual prefix without being nested. Resolving first and using `is_relative_to` closes both. |
| Failure mode | Raise `PathEscapeError` | Return `None` / a boolean | A path escape is a programming or input error worth a loud failure — silently returning `None` invites a caller to forget to check it. |

## References

- Used by `docs/llds/ctrl-capability.md`'s read-only file-lookup capability (M2.2) and `docs/llds/ctrl-worktree.md` (M2.3)
