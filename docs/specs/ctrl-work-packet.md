# Controller: Work Packet Specs

Specs for `modok_controller.work_packet`.

LLD: `docs/llds/ctrl-work-packet.md`

---

## Test Level Convention

- **[U]** — Unit test.
- **[C]** — Contract test against a real SQLite file (throwaway, via `tmp_path`), not mocked.

---

## Token estimation

- [x] **CTRL-WP-001** [U]: `estimate_tokens(text)` shall return a deterministic value derived only from `text`'s length (no model call, no network access), such that two calls with the same input always return the same result.

## Packing — required vs. optional

- [x] **CTRL-WP-002** [U]: `pack_work_packet` shall include every reference from `compiled.references` whose `kind` is not `"maps"` or `"laps"` ("required"), in their original order, as long as the cumulative token cost stays within `token_budget - reserved_output_tokens`.
- [x] **CTRL-WP-003** [U]: `pack_work_packet` shall raise `WorkPacketTooLargeError`, and persist nothing, when a required reference does not fit within the remaining budget — it shall never silently omit a required reference.
- [x] **CTRL-WP-004** [U]: `pack_work_packet` shall include `"maps"`/`"laps"` references ("optional") only while budget remains after all required references are included, silently skipping (not raising for) any optional reference that does not fit.
- [x] **CTRL-WP-005** [U]: `pack_work_packet` shall raise `WorkPacketTooLargeError` when the packet's fixed fields (objective, acceptance criteria, allowed paths, spec references, tool names, output schema, verification commands) alone exceed `token_budget - reserved_output_tokens`, before considering any reference.
- [x] **CTRL-WP-006** [U]: `pack_work_packet` shall set `WorkPacket.token_estimate` to the actual accumulated token cost of everything included, not to `token_budget`.

## Pointer-first persistence

- [x] **CTRL-WP-007** [C]: `save_work_packet(packet, max_bytes=...)` shall write a row to the `work_packets` table in `run_state.db` such that `load_work_packet(packet.packet_id)` returns an equal `WorkPacket`.
- [x] **CTRL-WP-008** [C]: `save_work_packet` shall raise, and write nothing, when the packet's serialized size exceeds `max_bytes` — this bound is enforced at the persistence boundary itself, independent of whether the packer already bounded the packet.
- [x] **CTRL-WP-009** [U]: `load_work_packet` shall return `None`, not raise, for a `packet_id` that was never saved.
