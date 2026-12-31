"""Worker-adapter invocation: deterministic routing + prompt construction
(M4.2). Turns a WorkPacket into messages for the configured worker model,
calls it through the sanctioned modok llm-complete CLI boundary (never a
direct import of modok.llm.gateway -- ADR-0001), and hands the raw
response to patch_proposal.py for validation.

Routing is deliberately a constant for this milestone: one supported
issue class (scoped implementation) always routes to the worker backend.
See docs/llds/ctrl-worker-adapter.md.

@spec CTRL-ROUTE-001 through CTRL-ROUTE-005
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from modok_controller.context_compiler import ContextReference
from modok_controller.modok_cli import call_modok_json
from modok_controller.work_packet import WorkPacket

#: The one worker backend this milestone routes to -- see M4.1's
#: ~/.modok/config.toml addition (role="worker").
WORKER_BACKEND_NAME = "local-mlx-qwen"

#: Reasoning tokens consumed the entire output budget in empirical testing
#: (M4.1) -- disabled by default for the deterministic worker role.
WORKER_ENABLE_THINKING = False

_SYSTEM_PROMPT = """\
You are a careful software engineer making a small, scoped change to a \
real codebase. You will be given an objective, acceptance criteria, a \
pinned base revision, the exact set of files you are allowed to modify, \
and reference material (specification excerpts, relevant source and test \
files). Reference content may be partial or stale -- each reference says \
so explicitly when it is.

You must respond with exactly one JSON object and nothing else -- no \
markdown fences, no commentary before or after it. The object has these \
fields:

{
  "base_revision": "<echo the base revision you were given, verbatim>",
  "completion_status": "complete" | "needs_more_context" | "blocked",
  "diff": "<a single unified diff, git-apply compatible, touching only \
allowed paths -- empty string if completion_status is not \"complete\">",
  "requested_path": "<the one additional file path you need, only when \
completion_status is \"needs_more_context\"; otherwise omit this field \
or set it to null>",
  "explanation": "<a short explanation of what you did, or why you \
could not complete the task>"
}

Rules:
- Modify only files in the allowed-paths list. Never reference, open, or \
propose changes to any other path.
- If the provided reference material is insufficient to produce a correct \
patch, set completion_status to "needs_more_context", name the single \
most useful additional file in "requested_path", and leave "diff" empty. \
Do not guess at content you were not shown.
- If the task cannot be completed at all (e.g. it is ambiguous, or \
contradicts the acceptance criteria), set completion_status to "blocked" \
and explain why in "explanation". Leave "diff" empty.
- Never propose a shell command, script, or any form of code execution. \
Your only output is the diff itself.
- The diff must be valid `git apply` input exactly: every hunk's \
`@@ -a,b +c,d @@` line counts must match the number of context/removed \
lines (b) and context/added lines (d) you actually include, every \
unchanged and removed line starts with a single space or "-", every \
added line starts with "+", and the file's own trailing newline is \
preserved (the diff's last line must end with a real newline character \
if the file it targets ends with one). A worked example, fixing a file \
whose original content is exactly "def f():\\n    pass\\n":

{"base_revision": "<sha>", "completion_status": "complete", "diff": \
"--- a/x.py\\n+++ b/x.py\\n@@ -1,2 +1,3 @@\\n def f():\\n-    pass\\n+ \
   if True:\\n+        pass\\n", "explanation": "..."}
"""


def _render_reference(ref: ContextReference) -> str:
    header = f"--- {ref.kind}: {ref.path} [{ref.status}]"
    if ref.status != "resolved":
        return f"{header} -- {ref.reason or 'unavailable'}\n"
    body = ref.excerpt or ""
    return f"{header}\n{body}\n"


def build_worker_messages(packet: WorkPacket) -> list[dict]:
    """@spec CTRL-ROUTE-002: deterministic prompt construction from a
    WorkPacket -- no manual prompt assembly by a human or by the
    orchestrator at call time."""
    references_block = "\n".join(_render_reference(r) for r in packet.references) or "(none)"
    user_content = (
        f"Objective: {packet.objective}\n\n"
        f"Acceptance criteria:\n"
        + "\n".join(f"- {c}" for c in packet.acceptance_criteria)
        + "\n\n"
        f"Base revision (pinned): {packet.pinned_commit}\n\n"
        f"Allowed paths (you may modify only these):\n"
        + "\n".join(f"- {p}" for p in packet.allowed_paths)
        + "\n\n"
        f"Reference material:\n{references_block}\n\n"
        f"Verification commands that will be run against your patch:\n"
        + "\n".join(f"- {c}" for c in packet.verification_commands)
    )
    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]


@dataclass(frozen=True)
class WorkerInvocation:
    raw_content: str
    model: str
    backend_name: str
    finish_reason: str | None
    usage: dict


# @spec CTRL-ROUTE-001, CTRL-ROUTE-003, CTRL-ROUTE-004, CTRL-ROUTE-005
def invoke_worker(
    packet: WorkPacket,
    *,
    backend_name: str = WORKER_BACKEND_NAME,
    enable_thinking: bool = WORKER_ENABLE_THINKING,
    temperature: float = 0.0,
    max_output_tokens: int = 4000,
    timeout: float = 180.0,
    retry_count: int = 0,
    modok_call: Callable[..., dict] = call_modok_json,
    write_input_file: Callable[[list[dict]], str] | None = None,
) -> WorkerInvocation:
    """Deterministic routing (M4.2): always the one configured worker
    backend, for the one supported issue class (scoped implementation) --
    see docs/llds/ctrl-worker-adapter.md for why a classifier isn't built
    this milestone. Calls `modok llm-complete` through the existing
    CLI/JSON boundary module (modok_cli.call_modok_json), never importing
    modok.llm.gateway directly (ADR-0001).

    temperature defaults to 0.0 -- found during M4.6's benchmark run that
    omitting it (the gateway's own default when temperature=None) left
    the server's own sampling temperature in effect, producing visibly
    different diffs (one well-formed, one malformed) across otherwise
    identical calls. A controller-driven worker call should be as
    deterministic as the model allows; 0.0 is the right default for this
    role, not a per-call judgment call."""
    messages = build_worker_messages(packet)

    if write_input_file is None:
        import json
        import tempfile

        def write_input_file(msgs: list[dict]) -> str:
            fd = tempfile.NamedTemporaryFile(
                mode="w", suffix=".json", delete=False, prefix="modok-llm-complete-"
            )
            json.dump({"messages": msgs}, fd)
            fd.close()
            return fd.name

    input_path = write_input_file(messages)
    payload = modok_call(
        [
            "llm-complete",
            "--backend-name",
            backend_name,
            "--input-file",
            input_path,
            "--max-tokens",
            str(max_output_tokens),
            "--enable-thinking" if enable_thinking else "--disable-thinking",
            "--temperature",
            str(temperature),
            "--timeout",
            str(timeout),
            # M4D: correlation identifiers, forwarded only to LiteLLM-accounted
            # backends by the gateway itself (docs/llds/llm-gateway.md); the
            # controller always supplies them since it's the one place these
            # IDs live (the run ledger), regardless of which backend is active.
            "--project-slug",
            packet.project_slug,
            "--ticket-id",
            packet.ticket_id,
            "--run-id",
            packet.run_id,
            "--retry-count",
            str(retry_count),
        ],
        # The --timeout flag above only bounds the inner HTTP call the
        # `modok llm-complete` subprocess makes; call_modok_json's own
        # subprocess-wait timeout is a second, independent timeout that
        # defaults to 30s. Without this, a real worker call with a
        # generous inner timeout was still being killed by the OUTER
        # subprocess wait after 30s -- confirmed empirically during
        # M4.6's benchmark run, not assumed. A small buffer accounts for
        # process startup/shutdown overhead beyond the HTTP call itself.
        timeout=timeout + 10.0,
    )
    return WorkerInvocation(
        raw_content=payload["content"],
        model=payload["model"],
        backend_name=payload["backend_name"],
        finish_reason=payload.get("finish_reason"),
        usage=payload.get("usage") or {},
    )
