"""Batch ingest accepts only the supported native currencies (USD/INR/EUR/GBP)."""
from __future__ import annotations

import pytest

from app.engines.ingestion import IngestionService, _ParsedRecord

_service = IngestionService.__new__(IngestionService)


def _record(currency: str | None) -> _ParsedRecord:
    raw = {"title_name": "T", "acquisition_cost_or_budget": "1000.00"}
    if currency is not None:
        raw["native_currency"] = currency
    return _ParsedRecord(row_index=0, raw=raw)


@pytest.mark.parametrize("currency", [None, "USD", "INR", "EUR", "GBP", "inr", " eur "])
def test_supported_or_blank_currency_is_accepted(currency: str | None) -> None:
    assert _service._validate(_record(currency)) is None


@pytest.mark.parametrize("currency", ["JPY", "RS", "EURO"])
def test_unsupported_currency_is_rejected(currency: str) -> None:
    rejection = _service._validate(_record(currency))
    assert rejection is not None
    assert rejection["field"] == "native_currency"
