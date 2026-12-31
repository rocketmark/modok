# Controller: Secret Redaction Specs

Specs for `modok_controller.redaction`.

LLD: `docs/llds/ctrl-redaction.md`

---

## Test Level Convention

- **[U]** — Unit test.

---

- [x] **CTRL-RED-001** [U]: `redact` shall replace any substring matching a GitHub token shape (`gh[pousr]_...`) with `<redacted:github-token>`.
- [x] **CTRL-RED-002** [U]: `redact` shall replace any substring matching an AWS access key shape (`AKIA[0-9A-Z]{16}`) with `<redacted:aws-key>`.
- [x] **CTRL-RED-003** [U]: `redact` shall replace a `Bearer <token>` substring with `Bearer <redacted:bearer-token>`, preserving the `Bearer` prefix for readability.
- [x] **CTRL-RED-004** [U]: `redact` shall replace a PEM private-key block (`-----BEGIN ... PRIVATE KEY-----` through its matching `-----END ... PRIVATE KEY-----`) with `<redacted:private-key>`.
- [x] **CTRL-RED-005** [U]: `redact` shall leave text containing none of the recognized shapes unchanged.
- [x] **CTRL-RED-006** [U]: `truncate(text, max_bytes)` shall return `text` unchanged when its UTF-8 encoding is at or under `max_bytes`.
- [x] **CTRL-RED-007** [U]: `truncate(text, max_bytes)` shall return a string whose UTF-8 encoding is at most `max_bytes` plus the length of the truncation marker, and shall append the marker, when `text` exceeds `max_bytes`.
