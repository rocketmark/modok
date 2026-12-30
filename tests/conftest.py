from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, patch


@pytest.fixture(autouse=True)
def _mock_llm_gateway(request):
    """Prevent any test from hitting real LLM endpoints.

    Tests that explicitly patch 'modok.retrieval.engine.gateway' via their own
    `with patch(...)` block override this fixture's mock for the duration of that
    block, so behaviour is unchanged for tests that already manage gateway mocks.
    """
    with patch("modok.retrieval.engine.gateway") as mock_gw:
        mock_gw.summarise_packet = AsyncMock(return_value="")
        mock_gw.parse_ticket = AsyncMock(return_value=None)
        yield mock_gw


@pytest.fixture(autouse=True)
def _isolate_event_journal(tmp_path, monkeypatch):
    """Prevent any test from writing to the real ~/.modok/event_journal.db.

    run_ingest_event's customer_issue branch (src/modok/webhook/pipeline.py)
    calls append_journal_entry() with no explicit path, so it resolves the
    module-level JOURNAL_PATH default at call time -- redirecting that
    default here is enough; tests that pass path= explicitly (e.g.
    tests/test_event_journal.py) are unaffected.
    """
    monkeypatch.setattr(
        "modok.ingestion.event_journal.JOURNAL_PATH", tmp_path / "event_journal.db"
    )
