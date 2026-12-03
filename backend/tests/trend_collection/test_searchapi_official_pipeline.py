"""Independent staging Collector/Writer tests; no external network or DB."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from app.trend_collection import searchapi_official_reader as reader_module
from app.trend_collection.freshness_policy import validate_snapshot_freshness
from app.trend_collection.searchapi_discovery import official_search_query
from app.trend_collection.searchapi_interest import (
    OFFICIAL_SCOPE,
    OfficialInterestSnapshot,
    SearchInterestAdapter,
)
from app.trend_collection.searchapi_official_reader import OfficialContentReader
from app.trend_collection.supply_adapter import INTEREST_HYBRID_SCOPE, SupplyBlocked

NOW = datetime(2026, 11, 29, 5, tzinfo=timezone.utc)
QUERY = "100일의 거짓말"
URL = "https://www.cjenm.com/ko/featured-contents/unknown-work/"


def page(child="드라마", name=QUERY):
    return (
        f"<html><head><title>{name} | {child} | CJ ENM</title></head>"
        f"<body><h1>{name}</h1></body></html>"
    ).encode()


def adapter(*, query=QUERY, html=None, url=URL, active=True, enabled=True):
    client = Mock()
    client.trending_now.return_value = {
        "search_parameters": {
            "engine": "google_trends_trending_now",
            "geo": "KR", "time": "past_24_hours",
        },
        "trends": [{
            "query": query, "start_date": "2026-11-29T03:00:00Z",
            "categories": ["entertainment"], "is_active": active,
        }],
    }
    client.official_search.return_value = {
        "search_parameters": {
            "engine": "google", "q": official_search_query(
                query, content_page=True,
            ), "gl": "kr", "hl": "ko",
        },
        "organic_results": [{"link": url}],
    }
    fetch = Mock(return_value=page() if html is None else html)
    reader = OfficialContentReader(fetch_html=fetch) if enabled else None
    return SearchInterestAdapter(
        client, topics={}, hybrid=True, clock=lambda: NOW,
        official_reader=reader,
    ), client, fetch


def test_unknown_work_independently_resolved_but_not_production_authorized():
    collector, cc, cf = adapter()
    writer, wc, wf = adapter()
    preview = json.loads(json.dumps(collector.collect_preview()))
    assert preview["scope"] == OFFICIAL_SCOPE
    assert preview["classification"]["method"] == "OFFICIAL_CONTENT"
    snapshot = writer.verify(preview, NOW + timedelta(seconds=1))
    assert type(snapshot) is OfficialInterestSnapshot
    assert snapshot.title == QUERY
    assert snapshot.child_name == "드라마"
    assert snapshot.thumbnail_url is None
    assert snapshot.official_evidence.evidence_ref == (
        preview["official_evidence"]["evidence_ref"]
    )
    cc.trending_now.assert_called_once()
    cc.official_search.assert_called_once_with(QUERY, content_page=True)
    cf.assert_called_once_with(URL)
    wc.trending_now.assert_called_once()
    wc.official_search.assert_not_called()
    wf.assert_called_once_with(URL)
    cc.related_news.assert_not_called()
    wc.related_news.assert_not_called()
    profile = SimpleNamespace(
        source=lambda _: SimpleNamespace(scope=INTEREST_HYBRID_SCOPE),
    )
    with pytest.raises(SupplyBlocked, match="SNAPSHOT_TYPE_NOT_SUPPORTED"):
        validate_snapshot_freshness(profile, snapshot, NOW + timedelta(seconds=1))


@pytest.mark.parametrize("html", [b"", page("영화"), page(name="다른 작품")])
def test_writer_rejects_missing_or_changed_evidence(html):
    collector, _, _ = adapter()
    writer, _, fetch = adapter(html=html)
    with pytest.raises(SupplyBlocked, match="INTEREST_CLASSIFICATION_UNCONFIRMED"):
        writer.verify(collector.collect_preview(), NOW)
    fetch.assert_called_once_with(URL)


def test_forged_category_or_digest_cannot_pass():
    collector, _, _ = adapter()
    preview = collector.collect_preview()
    preview["classification"]["child_name"] = "영화"
    preview["official_evidence"]["child_name"] = "영화"
    preview["official_evidence"]["evidence_ref"] = "a" * 64
    writer, _, _ = adapter()
    with pytest.raises(SupplyBlocked, match="INTEREST_CLASSIFICATION_UNCONFIRMED"):
        writer.verify(preview, NOW)


def test_untrusted_url_is_rejected_before_writer_calls():
    collector, _, _ = adapter()
    preview = collector.collect_preview()
    preview["official_evidence"]["source_url"] = "https://example.org/a/"
    writer, client, fetch = adapter()
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        writer.verify(preview, NOW)
    client.trending_now.assert_not_called()
    fetch.assert_not_called()


def test_legacy_scope_cannot_accept_official_preview():
    collector, _, _ = adapter()
    writer, client, fetch = adapter(enabled=False)
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_INVALID"):
        writer.verify(collector.collect_preview(), NOW)
    client.trending_now.assert_not_called()
    fetch.assert_not_called()


def test_rule_success_does_not_consume_fallback_requests():
    collector, client, fetch = adapter(query="신작 웹툰")
    preview = collector.collect_preview()
    assert preview["official_evidence"] is None
    client.official_search.assert_not_called()
    fetch.assert_not_called()


def test_rejected_or_inactive_query_does_not_trigger_discovery():
    for changes in ({"query": "사생활 논란"}, {"active": False}):
        collector, client, fetch = adapter(**changes)
        assert collector.collect_preview() is None
        client.official_search.assert_not_called()
        fetch.assert_not_called()


def test_no_official_link_or_wrong_title_remains_ineligible():
    for changes in ({"url": "https://example.org/a/"}, {"html": page("기타")}):
        collector, client, fetch = adapter(**changes)
        assert collector.collect_preview() is None
        client.official_search.assert_called_once()
        assert fetch.call_count <= 1


def test_reader_budget_is_one_even_after_failed_fetch():
    fetch = Mock(return_value=None)
    reader = OfficialContentReader(fetch_html=fetch)
    assert reader.read("https://example.org/a/") is None
    fetch.assert_not_called()
    assert reader.read(URL) is None
    assert reader.read(URL) is None
    fetch.assert_called_once_with(URL)


def test_disappeared_or_expired_observation_never_reads_official_page():
    collector, _, _ = adapter()
    preview = collector.collect_preview()
    writer, client, fetch = adapter(active=False)
    with pytest.raises(SupplyBlocked, match="INTEREST_OBSERVATION_UNCONFIRMED"):
        writer.verify(preview, NOW)
    client.trending_now.assert_called_once()
    fetch.assert_not_called()
    writer, client, fetch = adapter()
    with pytest.raises(SupplyBlocked, match="INTEREST_PREVIEW_EXPIRED"):
        writer.verify(preview, NOW + timedelta(minutes=11))
    client.trending_now.assert_not_called()
    fetch.assert_not_called()


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "192.168.1.1", "169.254.169.254", "224.0.0.1",
    "::1", "fe80::1", "::ffff:127.0.0.1",
])
def test_transport_rejects_non_public_or_special_dns(monkeypatch, ip):
    dns = Mock(return_value=[(0, 0, 0, "", (ip, 443))])
    connect = Mock()
    monkeypatch.setattr(reader_module.socket, "getaddrinfo", dns)
    monkeypatch.setattr(reader_module.socket, "create_connection", connect)
    assert OfficialContentReader().read(URL) is None
    dns.assert_called_once()
    connect.assert_not_called()


@pytest.mark.parametrize("status,encoding,media,body,expected", [
    (200, "identity", "text/html; charset=utf-8", page(), page()),
    (302, "identity", "text/html", page(), None),
    (200, "gzip", "text/html", page(), None),
    (200, "identity", "application/json", page(), None),
    (200, "identity", "text/html", b"x" * 512001, None),
])
def test_transport_pins_ip_and_validates_response(
    monkeypatch, status, encoding, media, body, expected,
):
    dns = Mock(return_value=[(0, 0, 0, "", ("8.8.8.8", 443))])
    connect = MagicMock()
    context = MagicMock()
    http = MagicMock()
    response = http.getresponse.return_value.__enter__.return_value
    response.status = status
    response.getheader.side_effect = lambda name, default="": {
        "Content-Encoding": encoding, "Content-Type": media,
    }.get(name, default)
    response.read.return_value = body
    monkeypatch.setattr(reader_module.socket, "getaddrinfo", dns)
    monkeypatch.setattr(reader_module.socket, "create_connection", connect)
    monkeypatch.setattr(reader_module.ssl, "create_default_context", lambda: context)
    monkeypatch.setattr(
        reader_module.http.client, "HTTPSConnection", lambda *a, **k: http,
    )
    assert OfficialContentReader().read(URL) == expected
    dns.assert_called_once()
    connect.assert_called_once_with(("8.8.8.8", 443), reader_module.TIMEOUT)
    context.wrap_socket.assert_called_once_with(
        connect.return_value.__enter__.return_value,
        server_hostname="www.cjenm.com",
    )
    http.request.assert_called_once()
    assert http.request.call_args.args == ("GET", "/ko/featured-contents/unknown-work/")
    if status != 200 or encoding != "identity" or not media.startswith("text/html"):
        response.read.assert_not_called()
    else:
        response.read.assert_called_once_with(reader_module.MAX_HTML_BYTES + 1)
    http.close.assert_called_once()
