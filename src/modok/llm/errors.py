from __future__ import annotations


class LLMGatewayError(Exception):
    pass


class LLMConfigError(LLMGatewayError):
    pass


class LLMUnavailableError(LLMGatewayError):
    pass


class LLMResponseError(LLMGatewayError):
    pass


class LLMBudgetUnavailableError(LLMGatewayError):
    """M4D (reused as-is by M4D-R's Bifrost backend): raised when an
    accounted backend's budget/accounting state cannot be positively
    confirmed, or when MODOK's own local admission ceiling refuses a
    cloud-capable call -- in either case the call is refused, never
    retried as if it were an ordinary transport failure.
    See docs/adr/0014-bifrost-native-gateway-supersedes-litellm.md."""

    pass
