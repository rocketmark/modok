# Controller: modok CLI/JSON Boundary Specs

Specs for `modok_controller.modok_cli` — the subprocess boundary to the diagnostic plane.

LLD: `docs/llds/ctrl-modok-cli-boundary.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies (subprocess mocked, no real `modok` invoked).

---

- [x] **CTRL-CLI-001** [U]: `call_modok_json(args)` shall invoke `modok <args>` as a subprocess, exactly as given (never appending `--json` or any other flag on the caller's behalf — different diagnostic-plane subcommands have different flag conventions; `recall`/`events` require an explicit `--json` to emit JSON, `retrieve` emits JSON unconditionally with no such flag, see `docs/llds/cli-json-contract.md`), and return the parsed JSON object when the process exits `0` and stdout is well-formed JSON containing `schema_version == 1`.
- [x] **CTRL-CLI-002** [U]: When the subprocess exits non-zero, `call_modok_json` shall raise `ModokCliError` naming the exit code and stderr content, without returning any value.
- [x] **CTRL-CLI-003** [U]: When stdout is not valid JSON, `call_modok_json` shall raise `ModokCliError` rather than propagating the underlying `JSONDecodeError` uncaught.
- [x] **CTRL-CLI-004** [U]: When the parsed JSON object has no `schema_version` key, or a `schema_version` other than `1`, `call_modok_json` shall raise `ModokCliError` rather than returning the payload.
- [x] **CTRL-CLI-005** [U]: When the subprocess does not complete within `timeout` seconds (default 30), `call_modok_json` shall raise `ModokCliError` rather than hanging the caller indefinitely.
