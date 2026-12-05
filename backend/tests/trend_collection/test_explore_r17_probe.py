"""Synthetic R17-B behavior; no systemd, real HTTP or operational writes."""

import hashlib
import json
import os
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.trend_collection.wikidata_client import WikidataRateLimited
from scripts import probe_explore_wikidata as probe


def client_with(outcomes):
    client = Mock()
    client._request.side_effect = outcomes

    def find_topic(topic):
        assert topic == probe.FIXTURE
        client._request(
            "action=query&list=search&srsearch=haswbstatement%3AP646%3D"
            "%2Fm%2F01b638&maxlag=5", require_success=False,
        )
        return client._request(
            "action=wbgetentities&ids=Q190868&maxlag=5", require_success=True,
        )

    client.find_topic.side_effect = find_topic
    return client


def test_two_exact_requests_available_without_content_output():
    client = client_with([{}, {"id": probe.QID, "secret": "fixture"}])
    result = probe.validate_result(probe.probe_client(client))
    assert result["status"] == "AVAILABLE"
    assert result["http_attempts"] == 2
    assert "secret" not in json.dumps(result)
    assert client._request.call_count == 2


@pytest.mark.parametrize("phase", [1, 2])
@pytest.mark.parametrize("reason", list(sorted(probe.RATE_REASONS)))
def test_rate_stops_at_observed_request(phase, reason):
    error = WikidataRateLimited(reason, {"Retry-After": "120"}, 1000)
    client = client_with(([{}] if phase == 2 else []) + [error])
    result = probe.validate_result(probe.probe_client(client))
    assert result["status"] == "RATE_LIMITED"
    assert result["reason"] == reason
    assert result["http_attempts"] == phase == client._request.call_count
    assert result["retry_not_before"] == 1120


def test_unknown_qid_is_not_available():
    client = client_with([{}, {"id": "Q1"}])
    assert probe.probe_client(client)["status"] == "NO_CONFIRMED_MATCH"


def test_wrong_query_never_reaches_transport():
    client = Mock()
    client.find_topic.side_effect = lambda _: client._request(
        "action=query&list=search&srsearch=unexpected&maxlag=5",
        require_success=False,
    )
    assert probe.probe_client(client)["status"] == "BLOCKED"
    client._request.assert_not_called()


def test_role_sequence_stops_on_first_failure(capsys):
    invoke = Mock(return_value={
        "status": "RATE_LIMITED", "reason": "WIKIDATA_MAXLAG",
        "phase": "REVERSE_LOOKUP", "http_attempts": 1,
        "retry_not_before": 1000,
    })
    check = Mock(return_value=("profile", "snapshot"))
    assert not probe.run_roles(invoke, check)
    invoke.assert_called_once_with("profile", "collect")
    assert check.call_count == 2
    assert json.loads(capsys.readouterr().out)["role"] == "collect"


def test_role_sequence_stops_on_state_change():
    invoke = Mock(return_value={
        "status": "AVAILABLE", "reason": "NONE", "phase": "ENTITY_DETAIL",
        "http_attempts": 2, "retry_not_before": None,
    })
    check = Mock(side_effect=[("profile", "before"), ("profile", "after")])
    with pytest.raises(RuntimeError, match="PROTECTED_STATE_CHANGED"):
        probe.run_roles(invoke, check)
    invoke.assert_called_once()


def test_two_roles_only(capsys):
    invoke = Mock(return_value={
        "status": "AVAILABLE", "reason": "NONE", "phase": "ENTITY_DETAIL",
        "http_attempts": 2, "retry_not_before": None,
    })
    assert probe.run_roles(invoke, lambda: ("profile", "unchanged"))
    assert [call.args[1] for call in invoke.call_args_list] == ["collect", "write"]
    assert len(capsys.readouterr().out.splitlines()) == 2


def test_worker_failure_still_checks_protected_state():
    invoke = Mock(side_effect=RuntimeError("PROBE_CHILD_BLOCKED"))
    check = Mock(return_value=("profile", "unchanged"))
    with pytest.raises(RuntimeError, match="PROBE_CHILD_BLOCKED"):
        probe.run_roles(invoke, check)
    assert check.call_count == 2
    invoke.assert_called_once()


@pytest.mark.parametrize("change", [
    {"http_attempts": 3}, {"http_attempts": True}, {"reason": "secret"},
    {"phase": "BEFORE_REQUEST"}, {"retry_not_before": 1000},
    {"unexpected": "raw content"},
])
def test_result_validation_fails_closed(change):
    result = {"status": "AVAILABLE", "reason": "NONE", "phase": "ENTITY_DETAIL",
              "http_attempts": 2, "retry_not_before": None}
    with pytest.raises(RuntimeError, match="PROBE_RESULT_INVALID"):
        probe.validate_result({**result, **change})


def test_guard_failure_prevents_any_role_call():
    invoke = Mock()
    check = Mock(side_effect=RuntimeError("SLOT6_NOT_DUE"))
    with pytest.raises(RuntimeError, match="SLOT6_NOT_DUE"):
        probe.run_roles(invoke, check)
    invoke.assert_not_called()


@pytest.mark.parametrize("state", ["COMMITTED", "STARTED", "COMMIT_UNKNOWN"])
def test_journal_readonly_and_unresolved_hold(tmp_path, state):
    directory = tmp_path / "journal"
    directory.mkdir(mode=0o700)
    path = directory / "journal.sqlite3"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE identity (journal_id TEXT);"
        "CREATE TABLE attempts (batch_id TEXT, attempt_id TEXT, "
        "profile_id TEXT, policy_version TEXT, target TEXT, mode TEXT, "
        "investigation_ref TEXT, state TEXT);"
    )
    conn.execute("INSERT INTO identity VALUES ('id')")
    conn.execute(
        "INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?)",
        ("old", "a", "profile", "version", "target", "AUTHORIZED_OPERATIONAL",
         "a", state),
    )
    conn.commit()
    conn.close()
    path.chmod(0o600)
    profile = SimpleNamespace(
        writer_uid=os.getuid(), journal_device=path.stat().st_dev,
        journal_inode=path.stat().st_ino, journal_id="id", target="target",
    )
    base = SimpleNamespace(JOURNAL_PATH=path, _root_directory=Mock(),
                           PROFILE="profile", VERSION="version")
    original = path.read_bytes()
    if state == "COMMITTED":
        assert probe.journal_snapshot(base, profile) == (
            hashlib.sha256(original).hexdigest()
        )
    else:
        with pytest.raises(RuntimeError, match="JOURNAL_UNRESOLVED_OR_INVALID"):
            probe.journal_snapshot(base, profile)
    assert path.read_bytes() == original
    assert list(directory.iterdir()) == [path]
