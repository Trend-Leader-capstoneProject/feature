"""Synthetic upstream responses only; no network or operational writes."""

import io
import json
from dataclasses import asdict
from email.message import Message
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError

import pytest

from app.trend_collection.searchapi_explore import Topic
from app.trend_collection.searchapi_explore_diagnostics import (
    ExploreDiagnostics,
    validate_diagnostics,
)
from app.trend_collection.searchapi_explore_evidence import ExploreEvidenceResolver
from app.trend_collection.wikidata_client import (
    ExploreWikidataClient,
    WikidataRateLimited,
)


def response(payload):
    stream = io.BytesIO(json.dumps(payload).encode())
    headers = Message()
    headers["Content-Type"] = "application/json"
    result = Mock(status=200, headers=headers, read1=stream.read1)
    context = MagicMock()
    context.__enter__.return_value = result
    return context


def failure(reason):
    headers = Message()
    headers["Retry-After"] = "120"
    if reason == "WIKIDATA_MAXLAG":
        result = response({"error": {"code": "maxlag", "info": "secret"}})
        result.__enter__.return_value.headers["Retry-After"] = "120"
        return result
    code = int(reason[-3:])
    return HTTPError("https://example.invalid", code, "secret", headers, io.BytesIO())


@pytest.mark.parametrize("phase", [1, 2])
@pytest.mark.parametrize("reason", [
    "WIKIDATA_HTTP_429", "WIKIDATA_HTTP_503", "WIKIDATA_MAXLAG",
])
def test_real_client_rate_diagnostics_preserve_hold(phase, reason):
    reverse = response({
        "query": {"searchinfo": {"totalhits": 1},
                  "search": [{"title": "Q1", "ns": 0}]},
    })
    opener = Mock()
    opener.open.side_effect = [failure(reason)] if phase == 1 else [
        reverse, failure(reason),
    ]
    client = ExploreWikidataClient(
        "fixture@example.invalid", opener=opener, wall_clock=lambda: 1000,
    )
    diag = ExploreDiagnostics(evidence_attempted=0, top_attempted=1)
    resolver = ExploreEvidenceResolver(
        "IT_DIGITAL", wikidata_factory=lambda: client, diagnostics=diag,
    )
    with pytest.raises(WikidataRateLimited) as error:
        resolver.resolve(Topic("/m/a", "Fixture Phone", "Smartphone", "top", 1, 100),
                         "IT_DIGITAL")
    # Adapter normally owns the evidence_attempted counter.
    diag.evidence_attempted = 1
    record = validate_diagnostics(asdict(diag))
    assert error.value.retry_not_before == 1120
    assert record["wikidata_http_attempts"] == phase == opener.open.call_count
    assert record["wikidata_rate_phase"] == (
        "REVERSE_LOOKUP" if phase == 1 else "ENTITY_DETAIL"
    )
    assert record["wikidata_rate_reason"] == reason
    assert record["wikidata_http_status"] == (
        200 if reason == "WIKIDATA_MAXLAG" else int(reason[-3:])
    )
    assert record["wikidata_retry_after_seconds"] == 120
    assert "secret" not in json.dumps(record)


@pytest.mark.parametrize("change", [
    {"wikidata_http_attempts": 17},
    {"wikidata_http_attempts": True},
    {"wikidata_rate_reason": "secret"},
    {"wikidata_rate_phase": "ENTITY_DETAIL"},
    {"wikidata_http_status": 429},
    {"wikidata_retry_after_seconds": 1},
])
def test_invalid_r17_diagnostics_are_rejected(change):
    with pytest.raises(ValueError, match="DIAGNOSTIC_INVALID"):
        validate_diagnostics({**asdict(ExploreDiagnostics()), **change})
