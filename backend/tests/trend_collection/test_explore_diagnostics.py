"""Explore diagnostics are bounded and independent of protected outcomes."""

import json
from contextlib import nullcontext
from dataclasses import asdict
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from app.trend_collection.searchapi_explore import parameters
from app.trend_collection.searchapi_explore_adapter import ExploreReviewAdapter
from app.trend_collection.searchapi_explore_diagnostics import (
    ExploreDiagnostics,
    validate_diagnostics,
)
from app.trend_collection.searchapi_explore_evidence import ExploreEvidenceResolver
from scripts import explore_supply_control as control, run_explore_supply as runner

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def test_empty_candidate_diagnostics_distinguish_classification_and_identity():
    data = {
        "search_metadata": {"status": "Success"},
        "search_parameters": parameters("IT_DIGITAL"),
        "related_topics": {
            "top": [
                {"id": "/m/a", "title": "Fixture Phone", "type": "Smartphone",
                 "value": "100", "extracted_value": 100},
                {"id": "/m/b", "title": "Fixture Other", "type": "Soccer club",
                 "value": "99", "extracted_value": 99},
            ],
            "rising": [],
        },
    }
    diagnostics = ExploreDiagnostics()
    client = Mock()
    client.find_topic.return_value = None
    resolver = ExploreEvidenceResolver(
        "IT_DIGITAL", wikidata_factory=lambda: client, diagnostics=diagnostics,
    )
    adapter = ExploreReviewAdapter(
        "IT_DIGITAL", fetch=lambda: data, resolve=resolver.resolve,
        diagnostics=diagnostics,
    )
    assert not adapter.collect(NOW).items
    assert diagnostics.discovered == 2
    assert diagnostics.classification_rejected == 1
    assert diagnostics.classification_unknown_type == 1
    assert diagnostics.evidence_attempted == 1
    assert diagnostics.identity_rejected == 1
    assert diagnostics.identity_lookup_rejected == 1
    assert diagnostics.eligible == 0
    assert diagnostics.top_attempted == 1
    assert validate_diagnostics(asdict(diagnostics)) == asdict(diagnostics)
    client.find_topic.assert_called_once_with("/m/a")


@pytest.mark.parametrize("change", [
    {"stage": "arbitrary secret"}, {"elapsed_ms": True},
    {"evidence_attempted": 9}, {"eligible": -1},
    {"arbitrary": "secret"}, {"rising_attempted": 1},
    {"classification_unknown_type": 1},
    {"identity_name_mismatch": 1},
    {"category_mapping_unknown": 1},
    {"game_binding_rejected": 1},
])
def test_invalid_diagnostic_fields_rejected(change):
    with pytest.raises(ValueError, match="DIAGNOSTIC_INVALID"):
        validate_diagnostics({**asdict(ExploreDiagnostics()), **change})


def test_scheduler_logs_only_validated_diagnostics(capsys):
    record = asdict(ExploreDiagnostics(stage="COMPLETE"))
    control._emit_diagnostics(json.dumps(record).encode(), 1, "GAME", "collect")
    output = capsys.readouterr()
    assert not output.out
    assert json.loads(output.err) == {
        "event": "EXPLORE_DIAGNOSTICS", "ordinal": 1,
        "root": "GAME", "role": "collect", "diagnostics": record,
    }

    for raw in (b"secret", b'{"stage":"APPROVAL","stage":"secret"}', b"x" * 4097):
        control._emit_diagnostics(raw, 1, "GAME", "write")
        output = capsys.readouterr()
        assert not output.out
        assert "secret" not in output.err
        assert json.loads(output.err)["event"] == "EXPLORE_DIAGNOSTICS_UNAVAILABLE"

    control._emit_diagnostics(b"secret", 1, "GAME", "write", timeout=True)
    output = capsys.readouterr()
    assert "secret" not in output.err
    assert json.loads(output.err)["event"] == "EXPLORE_CHILD_TIMEOUT"


def test_unknown_writer_hold_contract_unchanged():
    with pytest.raises(RuntimeError, match="EXPLORE_CHILD_OUTCOME_UNKNOWN"):
        control._result(
            2, {"status": "HOLD", "reason": "EXPLORE_OPERATION_BLOCKED"},
            "write", root="GAME", ordinal=1,
        )

@pytest.mark.parametrize("blocked", [False, True])
def test_role_stdout_contract_and_diagnostic_stage(monkeypatch, capsys, blocked):
    monkeypatch.setattr(runner.sys, "argv", ["runner", "collect"])
    monkeypatch.setattr(
        runner.base, "approved_cycle", lambda *a, **kw: nullcontext(object()),
    )
    monkeypatch.setattr(runner, "_read_slot", Mock(return_value=object()))
    monkeypatch.setattr(runner, "_assert_launcher", Mock())

    def role(profile, slot, raw, *, diagnostics):
        diagnostics.stage = "WIKIDATA" if blocked else "COMPLETE"
        if blocked:
            raise RuntimeError("fixture secret")
        return {"status": "NO_ELIGIBLE_CANDIDATE"}

    monkeypatch.setattr(runner, "run_role", role)
    assert runner.main() == (2 if blocked else 0)
    output = capsys.readouterr()
    expected = (
        {"status": "HOLD", "reason": "EXPLORE_OPERATION_BLOCKED"}
        if blocked else {"status": "NO_ELIGIBLE_CANDIDATE"}
    )
    assert json.loads(output.out) == expected
    assert "secret" not in output.err
    assert validate_diagnostics(json.loads(output.err))["stage"] == (
        "WIKIDATA" if blocked else "COMPLETE"
    )


def test_expanded_diagnostic_record_fits_existing_stderr_bound():
    record = asdict(ExploreDiagnostics(stage="COMPLETE"))
    assert len(json.dumps(record).encode()) <= 4096
    assert validate_diagnostics(record) == record
