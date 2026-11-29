"""Synthetic HTML only; no network, DB or publication permission."""

from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import quote

import pytest

from app.trend_collection.searchapi_discovery import TrendingLead
from app.trend_collection.searchapi_interest_classifier import classify
from app.trend_collection.searchapi_official_content import (
    MAX_HTML_BYTES,
    classify_official_content,
)

NOW = datetime(2026, 11, 29, 5, tzinfo=timezone.utc)
QUERY = "100일의 거짓말"
URL = "https://www.cjenm.com/ko/featured-contents/" + quote(
    QUERY.replace(" ", "-"),
) + "/"
LEAD = TrendingLead(QUERY, NOW, "", frozenset({"ENTERTAINMENT"}))


def page(name=QUERY, child="드라마", *, heading=None):
    heading = name if heading is None else heading
    return (
        f"<html><head><title>{name} | {child} | CJ ENM</title></head>"
        f"<body><h1>{heading}</h1></body></html>"
    ).encode()


def screen(html, *, lead=LEAD, url=URL, topics=None):
    return classify_official_content(
        lead, {} if topics is None else topics, source_url=url, html=html,
    )


@pytest.mark.parametrize("name,child", [
    (QUERY, "드라마"),
    ("미등록 신작 A", "영화"),
    ("미등록 프로그램 B", "예능"),
])
def test_unknown_work_resolved_from_exact_page_without_catalog(name, child):
    lead = replace(LEAD, query=name)
    url = "https://www.cjenm.com/ko/featured-contents/" + quote(
        name.replace(" ", "-"),
    ) + "/"
    assert classify(lead, {}).needs_evidence
    evidence = screen(page(name, child), lead=lead, url=url)
    assert evidence is not None
    assert (evidence.parent_code, evidence.child_name) == ("ENTERTAINMENT", child)
    assert evidence.source_url == url
    assert len(evidence.evidence_ref) == 64
    assert not hasattr(evidence, "publish_authorization")
    # A proposed category is not an operational classification or preview.
    assert not classify(lead, {}).eligible


@pytest.mark.parametrize("html", [
    page("다른 작품"),
    page(heading="다른 작품"),
    page(child="로맨스"),
    page(child="드라마 | 영화"),
    page().replace(b"<h1>", b"<h2>").replace(b"</h1>", b"</h2>"),
    page().replace(b"</body>", b"<h1>other</h1></body>"),
    page().replace(b"</head>", b"<title>other</title></head>"),
    page().replace(b"CJ ENM", b"Other Publisher"),
    b"<body><h1>fake</h1></body>",
    b"\xff",
    b"x" * (MAX_HTML_BYTES + 1),
])
def test_missing_conflicting_or_malformed_page_is_not_evidence(html):
    assert screen(html) is None


@pytest.mark.parametrize("url", [
    "http://www.cjenm.com/ko/featured-contents/work/",
    "https://www.cjenm.com.evil.test/ko/featured-contents/work/",
    "https://www.cjenm.com@evil.test/ko/featured-contents/work/",
    "https://www.cjenm.com:8443/ko/featured-contents/work/",
    "https://www.cjenm.com/ko/featured-contents/",
    "https://www.cjenm.com/ko/featured-contents/%2e%2e/",
    "https://www.cjenm.com/ko/featured-contents/a%2fb/",
    "https://www.cjenm.com/ko/featured-contents/a%5cb/",
    "https://www.cjenm.com/ko/featured-contents/a/?next=x",
    "https://www.cjenm.com/ko/news/work/",
    "https://www.cjenm.com/ko/featured-contents/a/#image",
])
def test_untrusted_or_non_detail_url_is_not_evidence(url):
    assert screen(page(), url=url) is None


def test_existing_policy_and_catalog_take_priority():
    for lead in (
        replace(LEAD, is_active=False),
        replace(LEAD, possible_root_codes=frozenset({"FOOD"})),
        replace(LEAD, query="사생활 논란"),
        replace(LEAD, query="영화"),
    ):
        assert screen(page(lead.query), lead=lead) is None
    assert screen(page(), topics={QUERY: ("ENTERTAINMENT", "드라마")}) is None


def test_fingerprint_binds_category_but_not_unrelated_page_markup():
    first = screen(page())
    repeated = screen(page().replace(b"</body>", b"<p>other</p></body>"))
    changed = screen(page(child="영화"))
    assert first is not None and repeated is not None and changed is not None
    assert first.evidence_ref == repeated.evidence_ref
    assert first.evidence_ref != changed.evidence_ref
