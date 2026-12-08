"""Real pipes and strict report schema, no live supplier or database."""

import copy
import json
import subprocess
import sys
from datetime import datetime, timezone

import pytest

from app.trend_collection.searchapi_interest_batch_v2 import collect_batch
from scripts import r20_supply_ipc as ipc, run_r20_supply as child

NOW = datetime(2026, 12, 7, 2, tzinfo=timezone.utc)


class Client:
    def trending_now(self):
        return {
            "search_parameters": {"engine": "google_trends_trending_now",
                                  "geo": "KR", "time": "past_24_hours"},
            "trends": [
                {"query": "RTX 5090 그래픽카드", "categories": ["technology"],
                 "is_active": True, "start_date": NOW.isoformat()},
                {"query": "별빛정원", "categories": ["entertainment"],
                 "is_active": True, "start_date": NOW.isoformat(),
                 "keywords": ["별빛정원 드라마"]},
            ],
        }


@pytest.fixture
def report():
    result = collect_batch(Client(), {}, clock=lambda: NOW)
    return json.loads(json.dumps(child.report(result.comparison, probe=True)))


def test_actual_generated_report_round_trips(report):
    assert ipc.validate_report(report, "probe") == report
    assert report["k1"]["raw_total"] == 2
    assert report["k1"]["eligible_by_root"]["IT_DIGITAL"] == 1
    supply = {k: v for k, v in report.items() if k != "pending_evidence"}
    assert ipc.validate_report(supply, "supply") == supply


@pytest.mark.parametrize("change", [
    "extra", "missing", "bool_count", "unknown_outcome", "sum",
    "unknown_keyword", "missing_root", "raw_disagreement",
    "supply_probe", "probe_sample_extra", "bad_sample_key",
    "bad_sample_pair", "oversized_sample",
])
def test_report_rejects_invalid_structure(report, change):
    raw = copy.deepcopy(report)
    mode = "probe"
    if change == "extra":
        raw["secret"] = "must not be returned"
    elif change == "missing":
        del raw["k1"]["selected_count"]
    elif change == "bool_count":
        raw["k1"]["raw_total"] = True
    elif change == "unknown_outcome":
        raw["k1"]["outcomes"] = {"SECRET": 2}
    elif change == "sum":
        raw["k1"]["outcomes"] = {}
    elif change == "unknown_keyword":
        raw["k1"]["keyword_statuses"] = {"SECRET": 1}
    elif change == "missing_root":
        del raw["k2"]["eligible_by_root"]["FOOD"]
    elif change == "raw_disagreement":
        raw["k2"]["raw_total"] = 3
        raw["k2"]["outcomes"]["INVALID_RECORD"] = 1
    elif change == "supply_probe":
        mode = "supply"
    elif change == "probe_sample_extra":
        raw["pending_evidence"].append({"secret": "not allowed"})
    elif change == "bad_sample_key":
        raw["pending_evidence"][0]["case_key"] = "f" * 64
    elif change == "bad_sample_pair":
        raw["pending_evidence"][0]["proposed_pair"] = ["FOOD", "기타"]
    else:
        raw["pending_evidence"] *= 11
    with pytest.raises(ValueError):
        ipc.validate_report(raw, mode)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pipe selector")
def test_duplex_transfer_and_reap():
    data = b"x" * 50000
    code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    process = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    try:
        assert ipc.exchange(process, data, limit=len(data), timeout=5) == data
        assert process.returncode == 0
    finally:
        ipc.reap(process)
    assert process.stdin.closed and process.stdout.closed


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pipe selector")
@pytest.mark.parametrize("scenario", ["overflow", "timeout"])
def test_live_process_limit_and_cleanup(scenario):
    code = ("import sys; sys.stdout.buffer.write(b'x'*1000000); "
            "sys.stdout.buffer.flush()" if scenario == "overflow"
            else "import time; time.sleep(30)")
    process = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    )
    try:
        if scenario == "overflow":
            with pytest.raises(RuntimeError, match="R20_CHILD_OUTPUT_INVALID"):
                ipc.exchange(process, b"{}", limit=65536, timeout=5)
        else:
            with pytest.raises(subprocess.TimeoutExpired):
                ipc.exchange(process, b"{}", limit=65536, timeout=0.2)
    finally:
        ipc.reap(process)
    assert process.poll() is not None
    assert process.stdin.closed and process.stdout.closed


@pytest.mark.parametrize("field, value", [
    ("scope_reasons", {"UNKNOWN_RAW_TAG": 1}),
    ("direct_methods", {"UNKNOWN_RAW_METHOD": 1}),
    ("direct_reasons", {}),
    ("assessed_by_hint", {"MULTI_ROOT": 999}),
    ("multi_tag_total", 999),
])
def test_new_diagnostics_remain_bounded(report, field, value):
    raw = copy.deepcopy(report)
    raw["k1"][field] = value
    with pytest.raises(ValueError):
        ipc.validate_report(raw, "probe")
