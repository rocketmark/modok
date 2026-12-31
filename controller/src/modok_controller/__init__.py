"""MODOK Controller -- Execution Controller plane.

Independent process, independent package, independent lifecycle from the
diagnostic plane (`modok`). Reaches `modok` exclusively through its CLI's
`--json` output -- never imports `modok.*` internals.

See docs/controller-high-level-design.md and docs/adr/0001-controller-plane-separation.md.
"""
