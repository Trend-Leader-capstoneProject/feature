"""Bounded Linux IPC and strict R20 report validation.

The probe sample is intentionally visible; never accept arbitrary report fields.
No provider calls, DB authority, reservations or retries are granted here.
"""

import os
import selectors
import subprocess
import time
from datetime import timedelta

from app.external_trends.normalizer import normalize_title
from app.trend_collection import searchapi_interest_batch_v2 as batch
from app.trend_collection.searchapi_discovery import _clean_text
from app.trend_collection.searchapi_interest_candidate_v2 import ROOT_ORDER, _digest
from app.trend_collection.searchapi_interest_contextual_v2 import V2_PAIRS
from app.trend_collection.searchapi_interest_review_v2 import (
    MAX_PENDING_SAMPLE,
    MAX_ROWS,
)

OUTCOMES = frozenset({
    "INVALID_RECORD", "OUT_OF_SCOPE", "INACTIVE_TREND", "STALE_TREND",
    "DUPLICATE_QUERY", "UNBOUND", "STALE_OR_FUTURE", "DIRECT_NOT_ELIGIBLE",
    "KEYWORD_CONFLICT", "REVIEW",
})
KEYWORDS = frozenset({
    "UNBOUND", "UNAVAILABLE", "DIRECT_BLOCKED", "NO_TYPE_CONTEXT",
    "POLICY_CONFLICT", "CONFLICT", "CORROBORATED", "PROPOSED",
})
COUNTS = frozenset({
    "raw_total", "duplicate_groups", "selected_count",
    "pending_evidence_total", "pending_proposed_total", "multi_tag_total",
})
SCOPE_REASONS = frozenset({
    "UNMAPPED_ONLY", "MIXED_MAPPED_UNMAPPED",
    "MIXED_ROOT_SCOPE", "EXCLUDED_ROOT_ONLY",
})
DIRECT_REASONS = frozenset({
    "OUT_OF_SCOPE", "INVALID_QUERY", "TOPIC_ELIGIBILITY_UNCONFIRMED",
    "CONTEXT_LIMIT", "AMBIGUOUS_QUERY_CONTEXT", "CATEGORY_CONFLICT",
    "NO_TYPE_CONTEXT", "NO_MATCHING_CONTEXT", "AMBIGUOUS_TYPE",
    "UNCONFIRMED_SUBJECT_CONTEXT", "ELIGIBLE",
})
DIRECT_METHODS = frozenset({
    "REJECTED", "POLICY_REJECTED", "NEEDS_EVIDENCE", "AMBIGUOUS_CONTEXT",
    "CATALOG_EXACT", "CATALOG_NORMALIZED", "RULE_EXACT", "CONTEXT_MATCHED",
})
HINTS = frozenset(ROOT_ORDER) | {"MULTI_ROOT"}


def _invalid():
    raise ValueError("CHILD_PROTOCOL_INVALID")


def _count(value, limit):
    return type(value) is int and 0 <= value <= limit


def _counts(raw, allowed, limit, *, exact=False):
    if (type(raw) is not dict or not raw.keys() <= allowed
            or (exact and raw.keys() != allowed)
            or not all(_count(value, limit) for value in raw.values())
            or sum(raw.values()) > limit):
        _invalid()
    return sum(raw.values())


def _summary(raw):
    if (type(raw) is not dict or raw.keys() != COUNTS | {
            "outcomes", "keyword_statuses", "eligible_by_root",
            "scope_reasons", "direct_reasons", "direct_methods", "assessed_by_hint",
    } or not all(_count(raw[key], MAX_ROWS) for key in COUNTS)):
        _invalid()
    total = raw["raw_total"]
    if (not _count(raw["duplicate_groups"], total // 2)
            or not raw["pending_proposed_total"] <= raw["pending_evidence_total"]
            <= total
            or _counts(raw["outcomes"], OUTCOMES, total) != total):
        _invalid()
    assessed = _counts(raw["keyword_statuses"], KEYWORDS, total)
    if (raw["multi_tag_total"] > total
            or _counts(raw["scope_reasons"], SCOPE_REASONS, total)
            != raw["outcomes"].get("OUT_OF_SCOPE", 0)
            or _counts(raw["direct_reasons"], DIRECT_REASONS, assessed) != assessed
            or _counts(raw["direct_methods"], DIRECT_METHODS, assessed) != assessed
            or _counts(raw["assessed_by_hint"], HINTS, assessed) != assessed):
        _invalid()
    eligible = _counts(raw["eligible_by_root"], set(ROOT_ORDER), total, exact=True)
    if (eligible != raw["outcomes"].get("REVIEW", 0)
            or not _count(raw["selected_count"], min(eligible, len(ROOT_ORDER)))):
        _invalid()
    return raw


def _sample(raw, contextual):
    if (type(raw) is not list or len(raw) != min(
            MAX_PENDING_SAMPLE, contextual["pending_evidence_total"],
    )):
        _invalid()
    keys = set()
    proposed = 0
    for item in raw:
        if type(item) is not dict or item.keys() != {
            "query", "case_key", "started_at_utc", "keyword_status", "proposed_pair",
        }:
            _invalid()
        query = _clean_text(item["query"], limit=255)
        title = normalize_title(query) if query is not None else None
        if (title is None
                or item["case_key"] != _digest(["KR", title.normalized_title])
                or item["case_key"] in keys
                or type(item["keyword_status"]) is not str
                or item["keyword_status"] not in {
                    "PROPOSED", "NO_TYPE_CONTEXT", "UNAVAILABLE",
                }):
            _invalid()
        keys.add(item["case_key"])
        stamp = batch._stamp(item["started_at_utc"])
        if (stamp.isoformat() != item["started_at_utc"]
                or stamp.utcoffset() != timedelta(0)):
            _invalid()
        pair = item["proposed_pair"]
        if item["keyword_status"] == "PROPOSED":
            if (type(pair) is not list or len(pair) != 2
                    or not all(type(value) is str for value in pair)
                    or pair[0] != "ENTERTAINMENT" or tuple(pair) not in V2_PAIRS):
                _invalid()
            proposed += 1
        elif pair is not None:
            _invalid()
    if proposed != min(MAX_PENDING_SAMPLE, contextual["pending_proposed_total"]):
        _invalid()


def validate_report(raw, mode):
    expected = {"k1", "k2", "pending_evidence"} if mode == "probe" else {"k1", "k2"}
    if (mode not in ("probe", "supply") or type(raw) is not dict
            or raw.keys() != expected):
        _invalid()
    direct, contextual = _summary(raw["k1"]), _summary(raw["k2"])
    if any(direct[key] != contextual[key] for key in (
        "raw_total", "duplicate_groups", "multi_tag_total", "scope_reasons",
        "direct_reasons", "direct_methods", "assessed_by_hint",
    )):
        _invalid()
    if mode == "probe":
        _sample(raw["pending_evidence"], contextual)
    return raw


def exchange(child, data, *, limit, timeout):
    """Read/write pipes concurrently with one monotonic deadline and byte cap."""
    deadline = time.monotonic() + timeout
    output = bytearray()
    offset = 0

    def remaining():
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired("R20 child", timeout)
        return left

    with selectors.DefaultSelector() as selector:
        os.set_blocking(child.stdin.fileno(), False)
        os.set_blocking(child.stdout.fileno(), False)
        selector.register(child.stdin, selectors.EVENT_WRITE)
        selector.register(child.stdout, selectors.EVENT_READ)
        while selector.get_map():
            for key, event in selector.select(remaining()):
                if event == selectors.EVENT_WRITE:
                    try:
                        offset += os.write(key.fd, data[offset:offset + 8192])
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                        continue
                    if offset == len(data):
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                else:
                    try:
                        chunk = os.read(key.fd, min(8192, limit + 1 - len(output)))
                    except BlockingIOError:
                        continue
                    if not chunk:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                    else:
                        output.extend(chunk)
                        if len(output) > limit:
                            raise RuntimeError("R20_CHILD_OUTPUT_INVALID")
    child.wait(timeout=remaining())
    if offset != len(data):
        raise RuntimeError("R20_CHILD_OUTCOME_UNKNOWN")
    return bytes(output)


def reap(child, *, timeout=5):
    """Never perform an unbounded second communicate after a failed exchange."""
    try:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=timeout)
    finally:
        child.stdin.close()
        child.stdout.close()
