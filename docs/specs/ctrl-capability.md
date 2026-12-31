# Controller: Capability Contract & Result Envelope Specs

Specs for `modok_controller.capability`.

LLD: `docs/llds/ctrl-capability.md`

---

## Test Level Convention

- **[U]** — Unit test with mocked dependencies.

---

- [x] **CTRL-CAP-001** [U]: `CapabilityRegistry.register` shall raise `ValueError` when called twice with the same `CapabilitySpec.name`, rather than silently overwriting the first registration.
- [x] **CTRL-CAP-002** [U]: `CapabilityRegistry.get(name)` shall return `None` for any name never registered, and shall return the exact `(spec, fn)` pair passed to `register` for a name that was.
- [x] **CTRL-CAP-003** [U]: Two separate `CapabilityRegistry` instances shall never share registration state — registering a capability on one shall not make it visible via `.get`/`.names` on the other.
- [x] **CTRL-CAP-004** [U]: `CapabilityResult` shall be constructible with only `capability_name` and `status` required; all other fields shall default to values representing "nothing to report" (empty strings, `None`, empty tuple, zero).
