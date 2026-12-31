# Controller: Secret Redaction (M2.5)

*Execution Controller plane. `MODOK-Evolution-Plan.md` § M2.5: "redact secrets from reports."*

## Context and Design Philosophy

Repository scripts and their output are untrusted execution inputs (M2.4's own framing). A build or test command's stdout/stderr can easily echo back a secret it was handed — a token printed by a misconfigured script, an API key in a stack trace. This module scrubs well-known secret *shapes* before any output is stored as a `CapabilityResult` excerpt or artifact.

**Explicitly best-effort, not a security guarantee.** Pattern-based redaction catches known provider token formats and an `Authorization:`-style header — it cannot catch a secret with no recognizable shape (an arbitrary internal password, say). The real security boundary is M2.4's environment allowlisting (a secret is never *handed* to a sandboxed process in the first place unless the policy explicitly listed it) — redaction is a second, imperfect layer for whatever leaks through anyway, not the primary control.

## Module Layout

```
controller/src/modok_controller/redaction.py
    redact(text: str) -> str
    truncate(text: str, max_bytes: int) -> str
```

Recognized patterns (each replaced with `<redacted:kind>`): GitHub tokens (`gh[pousr]_[A-Za-z0-9]{20,}`), AWS access keys (`AKIA[0-9A-Z]{16}`), generic bearer tokens (`Bearer [A-Za-z0-9._-]{20,}`), generic `-----BEGIN ... PRIVATE KEY-----` PEM blocks.

`truncate` bounds a string to at most `max_bytes` (UTF-8 encoded), appending a `"\n... [truncated]"` marker when it cut something off, so a caller can always tell truncation happened rather than silently seeing a shorter string.

## Decisions & Alternatives

| Decision | Chosen | Alternatives Considered | Rationale |
|---|---|---|---|
| Scope | Known provider token *shapes* only | A generic high-entropy-string detector | High-entropy detection has a real false-positive rate (hashes, UUIDs, base64 content) that would make ordinary build output unreadable; the actual security control is env allowlisting, not this. |
| Redaction marker | `<redacted:kind>`, naming what was matched | A uniform `***` | Naming the kind (`<redacted:github-token>`) helps a human reviewing a report understand *why* something is missing, without revealing anything about the secret itself. |

## References

- `docs/llds/ctrl-sandbox.md` — the actual security boundary (environment allowlisting) this module is a second layer behind
