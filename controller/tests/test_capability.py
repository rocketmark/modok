"""Tests for modok_controller.capability -- the capability contract and
result envelope. Written before implementation (Phase 5)."""

from __future__ import annotations

import pytest

from modok_controller.capability import (
    CapabilityRegistry,
    CapabilityResult,
    CapabilitySpec,
    ResourceLimits,
    SideEffect,
)


def _spec(name="noop"):
    return CapabilitySpec(
        name=name,
        version=1,
        description="test capability",
        required_permissions=frozenset(),
        resource_limits=ResourceLimits(),
        idempotent=True,
        side_effect=SideEffect.NONE,
    )


def _fn(**kwargs):
    return CapabilityResult(capability_name="noop", status="ok")


# @spec CTRL-CAP-001
def test_register_twice_raises():
    registry = CapabilityRegistry()
    registry.register(_spec(), _fn)
    with pytest.raises(ValueError):
        registry.register(_spec(), _fn)


# @spec CTRL-CAP-002
def test_get_unregistered_returns_none():
    registry = CapabilityRegistry()
    assert registry.get("nonexistent") is None


# @spec CTRL-CAP-002
def test_get_returns_registered_pair():
    registry = CapabilityRegistry()
    spec = _spec()
    registry.register(spec, _fn)
    result = registry.get("noop")
    assert result == (spec, _fn)


# @spec CTRL-CAP-003
def test_registries_do_not_share_state():
    registry_a = CapabilityRegistry()
    registry_b = CapabilityRegistry()
    registry_a.register(_spec(), _fn)
    assert registry_b.get("noop") is None
    assert registry_a.names() == ["noop"]
    assert registry_b.names() == []


# @spec CTRL-CAP-004
def test_capability_result_minimal_construction():
    result = CapabilityResult(capability_name="x", status="ok")
    assert result.exit_code is None
    assert result.stdout_excerpt == ""
    assert result.stderr_excerpt == ""
    assert result.data is None
    assert result.duration_seconds == 0.0
    assert result.artifacts == ()
    assert result.error_message is None
